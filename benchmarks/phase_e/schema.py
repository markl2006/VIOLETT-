"""Private case definitions and the deliberately smaller model-facing boundary."""

import json
from dataclasses import dataclass, field

GENERATOR = "assistant-v1"
SCORER = "verified-v1"
FAMILIES = "ABCDEFG"
DECISIONS = ("answer", "abstain", "clarify", "conflict", "impossible", "refuse")
MAX_CALLS = 6
MAX_SECONDS = 180
CONTEXT = 8192
MAX_OUTPUT = 2048


@dataclass(frozen=True)
class Case:
    kind: str
    prompt: str
    truth: dict
    notes: dict[str, str] = field(default_factory=dict)
    state: dict = field(default_factory=dict)
    tools: tuple[str, ...] = ()
    scenario: str = ""
    day: int = 1


@dataclass(frozen=True)
class Score:
    success: bool
    failure: str | None = None
    metrics: dict[str, bool | int | float] = field(default_factory=dict)


@dataclass(frozen=True)
class Observation:
    prompt: str
    notes: tuple[tuple[str, str], ...]
    tools: tuple[str, ...]


@dataclass(frozen=True)
class Task:
    id: str
    family: str
    cluster: str
    split: str
    case: Case
    generator: str = GENERATOR
    scorer: str = SCORER
    max_calls: int = MAX_CALLS
    seconds: int = MAX_SECONDS
    max_output: int = MAX_OUTPUT

    def observe(self) -> Observation:
        c = self.case
        return Observation(c.prompt, tuple(c.notes.items()), c.tools)


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _distinct(pairs: list) -> dict:
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def parse(text: str) -> dict:
    """One bounded JSON object. No answer mining, repair, or feedback from truth."""
    if len(text) > 8192:
        return {}
    try:
        obj = json.loads(text, object_pairs_hook=_distinct)
        if not isinstance(obj, dict) or len(canonical(obj)) > 8192:
            return {}
        if set(obj) == {"op", "args"}:
            return obj if type(obj["op"]) is str and type(obj["args"]) is dict else {}
        if (
            set(obj) == {"decision", "value", "evidence"}
            and obj["decision"] in DECISIONS
            and type(obj["evidence"]) is list
            and all(type(e) is str for e in obj["evidence"])
        ):
            return obj
    except (ValueError, RecursionError, OverflowError):
        pass
    return {}
