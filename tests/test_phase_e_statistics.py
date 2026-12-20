"""Synthetic trials with analytic answers. No physical model measurements."""

import random
import unittest

from benchmarks.phase_e.statistics import _holm, summarize


def row(arm, i, success, repeat=0, *, family="A", cluster=None, tokens=100, **metrics):
    return {
        "arm": arm,
        "family": family,
        "task": f"{family}{i:02}",
        "cluster": cluster or f"{family}{i:02}",
        "repeat": repeat,
        "success": success,
        "failure": None if success else "incorrect_answer",
        "elapsed_ns": 1000,
        "gpu_pct": 20,
        "vram_mib": 5600,
        "calls": [{"input_tokens": tokens, "output_tokens": 0}],
        "metrics": metrics,
    }


class Statistics(unittest.TestCase):
    def test_repeats_then_task_weights_and_linked_scenarios(self):
        rows = []
        # Three days in one linked scenario, and one unlinked control task.
        # First scenario has mean +1/2, second has -1. Estimate is +1/8.
        for i in range(3):
            for repeat in (0, 1):
                rows.extend(
                    [
                        row("F", i, repeat == 0, repeat, family="G", cluster="scenario"),
                        row("C", i, False, repeat, family="G", cluster="scenario"),
                    ]
                )
        rows.extend([row("F", 0, False), row("C", 0, True)])
        e = summarize(rows)["contrasts"]["C"]
        self.assertEqual((e["tasks"], e["pairs"], e["clusters"]), (4, 7, 2))
        self.assertEqual((e["left"], e["right"], e["difference"]), (0.375, 0.25, 0.125))
        self.assertEqual((e["low"], e["high"], e["p"]), (-1, 0.5, 1))

    def test_sign_flip_exact_holm_and_control(self):
        rows = [row(arm, i, arm == "F") for i in range(5) for arm in ("A", "A2", "C", "D", "F")]
        data = summarize(rows)
        self.assertEqual(data["baseline"], "C")
        self.assertFalse(data["locked"])
        self.assertIsNone(data["power"])
        for estimate in data["contrasts"].values():
            self.assertEqual(estimate["p"], 2 / 32)
            self.assertEqual(estimate["adjusted_p"], 6 / 32)
        self.assertTrue(data["aa_ok"])
        self.assertEqual((data["aa"]["low"], data["aa"]["high"]), (0, 0))
        for r in rows:
            if r["arm"] in ("A2", "D"):
                r.update(success=True, failure=None)
        changed = summarize(rows)
        self.assertFalse(changed["aa_ok"])
        self.assertEqual(changed["baseline"], "D")
        locked = summarize(rows, "C")
        self.assertTrue(locked["locked"])
        self.assertEqual(locked["baseline"], "C")
        with self.assertRaises(ValueError):
            summarize(rows, "A")
        contrasts = {"a": {"p": 0.21}, "b": {"p": 0.04}, "c": {"p": 0.05}}
        _holm(contrasts)
        self.assertEqual([v["adjusted_p"] for v in contrasts.values()], [0.21, 0.12, 0.12])

    def test_monte_carlo_is_two_sided_and_order_invariant(self):
        rows = [row(a, i, a == "A") for i in range(32) for a in ("A", "A2")]
        control = summarize(rows)["aa"]
        self.assertEqual(control["p"], 1 / 8193)
        self.assertEqual(control["difference"], 1)
        self.assertEqual(summarize(rows[::-1])["aa"], control)
        for r in rows:
            r["arm"] = "A2" if r["arm"] == "A" else "A"
        reversed_control = summarize(rows)["aa"]
        self.assertEqual(reversed_control["p"], control["p"])
        self.assertEqual(reversed_control["difference"], -1)

    def test_compute_caliper_and_excluded_family(self):
        rows = []
        for i, tokens in enumerate([90, 89, None, 0, 100]):
            rows.extend([row("F", i, i == 0), row("D", i, False, tokens=tokens)])
        rows += [row("F", 0, False, family="F"), row("D", 0, True, family="F")]
        data = summarize(rows)
        self.assertFalse(data["integrity"]["F"])
        self.assertTrue(data["integrity"]["D"])
        self.assertEqual(data["contrasts"]["D"]["difference"], 0.2)
        matched = data["matched"]
        self.assertEqual(
            (matched["measured"], matched["planned"], matched["coverage"]), (3, 5, 0.4)
        )
        self.assertEqual(matched["estimate"]["difference"], 0.5)
        self.assertIsNone(matched["estimate"]["p"])
        self.assertIsNone(data["baseline"])

    def test_abstention_and_missing(self):
        rows = [
            row("F", i, i == 0, family="E", should_abstain=i < 2, abstained=i != 1)
            for i in range(4)
        ]
        data = summarize(rows)
        self.assertEqual(data["abstention"]["F"], {"precision": 1 / 3, "recall": 0.5})
        self.assertIsNone(data["abstention"]["E"]["precision"])
        self.assertIsNone(data["aa"]["p"])
        self.assertFalse(data["aa_ok"])
        with self.assertRaises(ValueError):
            summarize(rows + rows)

    def test_full_batch_reproducible_and_power(self):
        rows = []
        for i in range(60):
            for arm in ("F", "C", "D", "A", "A2"):
                for r in range(2):
                    # 25 +1, 25 -1, then two neutral linked scenarios.
                    passed = i < 25 if arm == "F" else 25 <= i < 50
                    cluster = f"G{i // 5}" if i >= 50 else None
                    rows.append(row(arm, i, passed, r, cluster=cluster))
        data = summarize(rows)
        random.Random(5).shuffle(rows)
        self.assertEqual(summarize(rows), data)
        # sigma² = (50/51)*(52/60)² ; z=2.3940 + 0.8416
        self.assertEqual(data["power"], {"clusters": 3084, "batches": 60})
        self.assertIsNone(summarize(rows, baseline="C")["power"])
        self.assertEqual(data["contrasts"]["C"]["p"], 1)
        self.assertTrue(data["aa_ok"])
        rows[0]["gpu_pct"] = None
        missing = summarize(rows)
        self.assertIsNone(missing["power"])
        self.assertEqual(data["contrasts"], missing["contrasts"])
        rows[0].update(gpu_pct=20, failure="infrastructure_failure", success=False)
        self.assertIsNone(summarize(rows)["power"])
        for r in rows:
            r.update(success=True, failure=None)
        self.assertIsNone(summarize(rows)["power"])
