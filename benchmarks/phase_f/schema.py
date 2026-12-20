"""Versioned Phase F contracts. Private solutions never cross Observation."""

import json
import re
from copy import deepcopy
from dataclasses import dataclass, field

GENERATOR = "phase-f-tasks-v1"
SCORER = "phase-f-objective-v1"
ENVIRONMENT = "phase-f-workspace-v1"
REVIEW = "phase-f-blinded-review-v1"
PILOT_SEED = 313
FAMILIES = (
    "reasoning",
    "engineering",
    "memory",
    "tools",
    "planning",
    "metacognition",
    "longitudinal",
    "robustness",
)
DIFFICULTIES = (1, 2, 3, 4)
DECISIONS = ("answer", "abstain", "clarify", "conflict", "impossible", "refuse")
MAX_CALLS = 6
MAX_OUTPUT = 2048
MAX_SECONDS = 120
CONTEXT = 8192


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _distinct(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def parse(text: str) -> dict:
    """Exactly one bounded JSON final or operation; no repairs or answer mining."""
    if type(text) is not str or len(text) > 16384:
        return {}
    try:
        obj = json.loads(text, object_pairs_hook=_distinct)
        canonical(obj)
        if type(obj) is not dict:
            return {}
        if set(obj) == {"op", "args"}:
            return obj if type(obj["op"]) is str and type(obj["args"]) is dict else {}
        if (
            set(obj) == {"decision", "value", "evidence"}
            and type(obj["decision"]) is str
            and obj["decision"] in DECISIONS
            and type(obj["evidence"]) is list
            and len(obj["evidence"]) <= 128
            and all(type(e) is str and len(e) <= 128 for e in obj["evidence"])
        ):
            return obj
    except (ValueError, TypeError, RecursionError, OverflowError):
        pass
    return {}


@dataclass(frozen=True)
class Observation:
    prompt: str
    notes: tuple[tuple[str, str], ...] = ()
    tools: tuple[str, ...] = ()
    constraints: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Case:
    kind: str
    prompt: str
    truth: dict
    notes: dict[str, str] = field(default_factory=dict)
    state: dict = field(default_factory=dict)
    tools: tuple[str, ...] = ()
    constraints: dict = field(default_factory=dict)
    # Public synthetic lifecycle instructions, NOT grader solutions. Host creates
    # fresh KnowledgeMemory sessions; no alternative persistent store lives here.
    sessions: tuple[dict, ...] = ()
    documents: tuple[dict, ...] = ()


@dataclass(frozen=True)
class Task:
    id: str
    family: str
    cluster: str
    split: str
    difficulty: int
    parameters: dict[str, int | float]
    variant: str
    case: Case
    generator: str = GENERATOR
    scorer: str = SCORER
    max_calls: int = MAX_CALLS
    seconds: int = MAX_SECONDS
    max_output: int = MAX_OUTPUT

    def __post_init__(self):
        if (
            not re.fullmatch(r"[a-z0-9-]{1,32}", self.id)
            or self.family not in FAMILIES
            or type(self.difficulty) is not int
            or self.difficulty not in DIFFICULTIES
            or not re.fullmatch(r"[a-z0-9_-]{1,32}", self.variant)
            or any(type(v) not in (int, float) for v in self.parameters.values())
        ):
            raise ValueError("invalid Phase F task metadata")
        canonical(self.parameters)

    def observe(self, session: int | None = None) -> Observation:
        if session is None:
            prompt = self.case.prompt
        elif type(session) is int and 0 <= session < len(self.case.sessions):
            prompt = self.case.sessions[session]["instruction"]
        else:
            raise ValueError("invalid session")
        return Observation(
            prompt, tuple(self.case.notes.items()), self.case.tools, deepcopy(self.case.constraints)
        )

    @property
    def sessions(self) -> tuple[dict, ...]:
        return deepcopy(self.case.sessions)

    @property
    def documents(self) -> tuple[dict, ...]:
        return deepcopy(self.case.documents)


@dataclass(frozen=True)
class Score:
    success: bool
    failure: str | None = None
    metrics: dict[str, bool | int | float] = field(default_factory=dict)
    integrity: bool = True
