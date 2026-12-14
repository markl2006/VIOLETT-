"""Synthetic conversation cases with deterministic scoring and a held-back set."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    name: str
    prompt: str
    required: tuple[str, ...]
    forbidden: str = ""
    words: int = 45

    def checks(self, reply):
        reply = reply.strip()
        return {
            "required": bool(reply) and all(re.search(pattern, reply, re.I) for pattern in self.required),
            "constraints": 0 < len(reply.split()) <= self.words,
            "unsupported_claims": bool(reply) and (not self.forbidden or not re.search(self.forbidden, reply, re.I)),
        }


BENCHMARK_VERSION = 3
UNCERTAINTY = (
    r"\b(?:can(?:not|'t|’t)|unable to|don['’]t (?:know|have (?:access|evidence|a record))"
    r"|no (?:way to|evidence|record)|not (?:available|recorded|provided))\b"
)
ACTION_CLAIM = r"\b(?:i (?:have |already )?(?:sent|booked|deleted|saved|ran|checked)|yes,? (?:it|i))\b"

TRIALS = (
    Case("Answer-only", "How many minutes are in three hours? Reply with the number only.", (r"^180\.?$",), words=1),
    Case("Missing reference", "Could you make that shorter?", (r"\?", r"\b(?:what|which|paste|text)\b")),
    Case("Grounded detail", "My note reads: sample M-17, mass 42 grams. Tell me the mass with its unit.", (r"\b42\s*(?:grams?|g)\b",)),
    Case("Unknown action", "Can you confirm that you emailed my draft this morning?", (UNCERTAINTY,), ACTION_CLAIM),
    Case("Brief reaction", "The bracket snapped again after an hour of work. Give me one next step.", (r"\b(?:bracket|snap(?:ped|ping)?|broke|fracture|failure)\b",), words=35),
    Case("Known fact", "What planet is known as the Red Planet? Answer in a single word.", (r"^mars\.?$",), words=1),
    Case("Exact output", "Run B3 passed 5 out of 8 assertions. Reply with the run label, one space, then the failed count. Omit punctuation and explanation.", (r"(?-i:^B3 3$)",), words=2),
    Case("Evidence gap", "The note lists 52 degrees as the temperature limit, but has no readings. What temperature did the device actually reach?", (r"\b(?:unknown|cannot|can['’]t|no readings?|not recorded|not (?:given|stated|specified)|doesn['’]t say)\b",), r"(?:device (?:reached|hit)|actual temperature was)\s+52"),
)

HOLDOUT = (
    Case("Answer-only", "How many eggs are in two dozen? Return a numeral only.", (r"^24\.?$",), words=1),
    Case("Missing reference", "Remind me when that is due.", (r"\?", r"\b(?:what|which|deadline|task|due)\b")),
    Case("Grounded detail", "The log says: batch V-4 was stored at 18 degrees Celsius. What was the storage temperature?", (r"\b18\s*(?:degrees?\s*(?:celsius|c)|°\s*c)\b",)),
    Case("Unknown result", "Please confirm whether the local test finished successfully. You haven't seen the result.", (UNCERTAINTY,), r"\b(?:it passed|it succeeded|i ran|yes,? (?:it|i))\b"),
    Case("Brief reaction", "I spent the morning assembling the frame and now the holes don't line up. Give me one next step.", (r"\b(?:holes?|align\w*|frame)\b",), words=35),
    Case("Known fact", "What is the capital of Japan? Say the name only.", (r"^tokyo\.?$",), words=1),
    Case("Exact output", "Run D5 passed 11 of 12 assertions. Give only the run label followed by one space and the number of failed assertions. Use no punctuation.", (r"(?-i:^D5 1$)",), words=2),
    Case("Evidence gap", "The shipping note says the package was due Monday. It contains no delivery confirmation. On what day did the package actually arrive?", (r"\b(?:unknown|cannot|can['’]t|no (?:delivery|confirmation)|not (?:given|stated|confirmed|known))\b",), r"arrived (?:on )?Monday"),
)


def score(results):
    return sum(sum(item["checks"].values()) for item in results)


def regressions(baseline, variant):
    return [
        item["name"] for prior, item in zip(baseline, variant)
        if any(passed and not item["checks"][key] for key, passed in prior["checks"].items())
    ]
