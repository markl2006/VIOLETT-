import unittest
from dataclasses import replace

from violett.prime.epistemics import Evidence, Support, assess, memory_support
from violett.prime.memory import Note


class EpistemicTests(unittest.TestCase):
    def test_dispute_then_correction_and_expiration(self) -> None:
        left = Evidence("check1", "red", Support.VERIFIED, 1, confidence=1)
        right = Evidence("check2", "blue", Support.VERIFIED, 2, confidence=1)
        correction = replace(right, source="check3", observed=3, replaces="check1", expires=4)
        history = [left, replace(right, expires=4), correction]
        self.assertEqual(assess(history, 1).value, "red")
        self.assertEqual(assess(history, 2).status, Support.DISPUTED)
        self.assertEqual(assess(history, 3).value, "blue")
        self.assertEqual(assess(history, 3).sources, ("check2", "check3"))
        self.assertEqual(assess(history, 4).status, Support.UNKNOWN)
        with self.assertRaises(ValueError):
            replace(correction, status=Support.INFERRED)

    def test_no_vote_or_memory_shortcut(self) -> None:
        note = Note("model", "fact", "verified!", "untrusted", inferred=True)
        e = Evidence(note.source, note.text, memory_support(note), 0, confidence=0.2)
        self.assertEqual(assess([e] * 1000, 1), assess([e], 1))
        self.assertEqual(assess([e], 1).status, Support.INFERRED)
        self.assertEqual(memory_support(replace(note, inferred=False)), Support.ASSUMED)
        self.assertEqual(memory_support(replace(note, kind="conflict")), Support.DISPUTED)
        sim = replace(e, status=Support.SIMULATED)
        self.assertEqual(assess([sim], 1).status, Support.SIMULATED)

    def test_revision_retires_prior_observations_only(self) -> None:
        old = Evidence("sensor", "red", Support.VERIFIED, 1)
        change = replace(old, observed=2, value="blue", replaces="sensor")
        self.assertEqual(assess([old, change], 2).value, "blue")
        fresh = replace(old, observed=3)
        self.assertEqual(assess([old, change, fresh], 3).status, Support.DISPUTED)
        self.assertEqual(assess([fresh, change, old], 3).status, Support.DISPUTED)
