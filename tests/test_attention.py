import unittest
from dataclasses import replace

from violett.prime.attention import Action, Attention, Offer


class AttentionTests(unittest.TestCase):
    def test_event_gates(self) -> None:
        decide = Attention().select
        o = Offer("high", Action.EXPERIMENT, 1, 1, 1, 1, 1)
        self.assertIs(decide([]).action, Action.IDLE)
        self.assertIs(decide([replace(o, progress=0)]).action, Action.IDLE)
        self.assertIs(decide([replace(o, ready=False)]).action, Action.DEFER)
        self.assertIs(decide([o], busy=True).action, Action.DEFER)
        self.assertIs(decide([o], quiet=True).action, Action.DEFER)
        response = replace(o, action=Action.RESPOND, task_id="chat", value=0)
        self.assertIs(decide([o, response], quiet=True).action, Action.RESPOND)
        for key in ("value", "gap", "progress", "urgency"):
            low = replace(o, task_id="low", **{key: 0.0})
            self.assertEqual(decide([low, o]).task_id, "high")
        with self.assertRaises(ValueError):
            replace(o, cost=float("nan"))
