"""A matched scheduling simulation where hidden outcomes determine utility."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from benchmarks import attention as bench
from violett.prime.attention import Action, Attention, Decision, Offer


class AttentionBenchmarkTests(unittest.TestCase):
    def test_reproducible_events_competing_actions_and_control_paths(self) -> None:
        events = bench.scenarios(263)
        self.assertEqual(events, bench.scenarios(263))
        self.assertNotEqual(events, bench.scenarios(264))
        self.assertEqual(
            {e.required for e in events}, {None, Action.DEFER, Action.RESPOND, Action.IDLE}
        )
        self.assertTrue(any(e.quiet for e in events))
        self.assertTrue(any(e.busy for e in events))
        self.assertTrue(any(e.offers and not any(o.ready for o in e.offers) for e in events))
        for event in events:
            if event.required is None:
                self.assertGreaterEqual(sum(o.ready for o in event.offers), 2)
                self.assertEqual(
                    {o.task_id for o in event.offers}, {r.task_id for r in event.outcomes}
                )
                self.assertTrue(all(0 < o.spent <= 10 for o in event.outcomes))
        for seed in (-1, True, 2**31):
            with self.assertRaises(ValueError):
                bench.scenarios(seed)

    def test_same_opportunities_and_realized_costs(self) -> None:
        report = bench.run(263)
        self.assertEqual(report, bench.run(263))
        self.assertEqual(set(report.results), {"attention", "fifo", "fixed", "random"})
        self.assertEqual(report.events, 240)
        ceiling = set()
        for s in report.results.values():
            self.assertEqual((s.choices, s.controls, s.control_failures), (144, 96, 0))
            self.assertEqual(s.dispatches + s.idle, s.choices)
            self.assertEqual(s.net, s.earned - s.spent)
            self.assertLessEqual(s.spent, report.cost_limit * s.dispatches)
            self.assertLessEqual(s.justified_idle, s.idle)
            self.assertEqual(sum(s.actions.values()), s.choices)
            ceiling.add(s.net + s.regret)
        self.assertEqual(len(ceiling), 1)
        policy = report.results["attention"]
        self.assertGreater(policy.justified_idle, 0)
        self.assertGreater(policy.regret, 0)
        for name, comparison in report.paired.items():
            self.assertEqual(comparison.wins + comparison.losses + comparison.ties, policy.choices)
            self.assertGreater(comparison.losses, 0)
            self.assertAlmostEqual(
                comparison.mean_gain,
                (policy.net - report.results[name].net) / policy.choices,
                places=4,
            )
            self.assertLess(0, comparison.lower)
            self.assertLess(comparison.lower, comparison.mean_gain)
            self.assertLess(comparison.mean_gain, comparison.upper)

    def test_scores_come_from_outcomes_and_ignore_unavailable_tasks(self) -> None:
        high = Offer("high", Action.RETRIEVE, 1, 1, 1, 1, 0.1)
        low = Offer("low", Action.VERIFY, 0.2, 0.3, 0.3, 0.2, 0.4)
        waiting = replace(high, task_id="waiting", ready=False)
        receipts = (
            bench.Outcome("high", 0, 8),
            bench.Outcome("low", 11, 2),
            bench.Outcome("waiting", 30, 1),
        )
        event = bench.Event(0, 0, (low, high, waiting), False, False, None, receipts)
        missed, _ = bench._score("attention", (event,), 263)
        fifo, _ = bench._score("fifo", (event,), 263)
        self.assertEqual((missed.net, missed.regret), (-8, 17))
        self.assertEqual((fifo.net, fifo.regret), (9, 0))
        changed = replace(event, outcomes=(replace(receipts[0], earned=25), *receipts[1:]))
        successful, _ = bench._score("attention", (changed,), 263)
        self.assertEqual(missed.actions, successful.actions)
        self.assertEqual((successful.net, successful.regret), (17, 0))

    def test_unavailable_or_overbudget_dispatch_cannot_score(self) -> None:
        event = next(e for e in bench.scenarios(2) if e.required is None)
        with (
            patch.object(
                Attention, "select", return_value=Decision("missing", Action.VERIFY, "", ())
            ),
            self.assertRaises(ValueError),
        ):
            bench._score("attention", (event,), 2)
        expensive = tuple(replace(r, spent=11) for r in event.outcomes)
        with self.assertRaises(ValueError):
            bench._score("fifo", (replace(event, outcomes=expensive),), 2)

    def test_control_violations_are_counted_separately(self) -> None:
        emergency = next(e for e in bench.scenarios(5) if e.required is Action.RESPOND)
        with patch.object(Attention, "select", return_value=Decision("", Action.IDLE, "", ())):
            summary, rewards = bench._score("attention", (emergency,), 5)
        self.assertEqual((summary.control_failures, summary.controls), (1, 1))
        self.assertEqual(rewards, [])
