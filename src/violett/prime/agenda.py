"""AUT-001. Rebuild a private investigation from a PRIME task's versioned events."""

import json
from dataclasses import dataclass
from math import isfinite
from typing import Any

from .attention import Action, Offer
from .epistemics import Belief, Evidence, Support, assess
from .experiment_families import RETRIEVAL, Evaluation, ExperimentFamily, Observation, family
from .sandbox import SECONDS
from .work import Event

# Existing schema-1 retrieval goals predate a family discriminator.
VERSION = RETRIEVAL.version
QUESTION = RETRIEVAL.question
CRITERIA = RETRIEVAL.criteria


@dataclass(frozen=True)
class Goal:
    seed: int
    expires: float
    value: float = 1.0
    calls: int = 4
    control: str = ""
    dataset_version: int = VERSION
    family: str = RETRIEVAL.name

    def __post_init__(self) -> None:
        if (
            type(self.seed) is not int
            or not 0 <= self.seed < 2**31
            or type(self.expires) not in (float, int)
            or not isfinite(self.expires)
            or type(self.value) not in (float, int)
            or not 0 <= self.value <= 1
            or type(self.calls) is not int
            or not 1 <= self.calls <= 5
            or type(self.control) is not str
            or self.control not in ("", *self.experiment.candidates[1:])
            or type(self.dataset_version) is not int
            or self.dataset_version < 1
        ):
            raise ValueError("Invalid synthetic investigation goal")

    @property
    def experiment(self) -> ExperimentFamily:
        return family(self.family)

    @property
    def compatible(self) -> bool:
        return self.dataset_version == (
            VERSION if self.experiment is RETRIEVAL else self.experiment.version
        )

    @property
    def candidate(self) -> str:
        return self.control or self.experiment.candidates[0]


@dataclass(frozen=True)
class Entry:
    revision: int
    name: str
    at: float
    data: dict[str, Any]


@dataclass(frozen=True)
class AgendaItem:
    task_id: str
    revision: int
    goal: Goal
    approved: int
    used: int
    observation: Observation | None
    hypothesis: str
    evaluation: Evaluation | None
    verified: bool
    belief: Belief
    stop: str
    review: str
    trace: tuple[Entry, ...]

    @property
    def next_action(self) -> Action:
        if self.stop:
            return Action.IDLE
        if not self.approved:
            return Action.APPROVAL
        if not self.observation:
            return Action.RETRIEVE
        if not self.hypothesis:
            return Action.INVESTIGATE
        if not self.evaluation:
            return Action.EXPERIMENT
        if not self.verified:
            return Action.VERIFY
        return Action.CONSOLIDATE

    def offer(self, now: float) -> Offer:
        action = self.next_action
        cost = {Action.RETRIEVE: 0.2, Action.EXPERIMENT: 0.6, Action.VERIFY: 0.6}.get(action, 0.02)
        gap = (
            1
            if not self.observation
            else min(1, 0.5 + self.observation.failed / self.observation.total)
        )
        urgency = min(1, max(0, 1 - (self.goal.expires - now) / 3600))
        progress = 0.6 if action in (Action.RETRIEVE, Action.APPROVAL) else 0.9
        return Offer(self.task_id, action, self.goal.value, gap, progress, urgency, cost)


def project(events: list[Event], now: float) -> AgendaItem:
    if not events or events[-1].name == "erased":
        raise LookupError("Investigation unavailable")
    entries = []
    for i, event in enumerate(events, 1):
        if event.fields.get("version") != 1 or event.fields.get("revision") != i:
            raise ValueError("Unsupported agenda revision")
        entries.append(Entry(i, event.name, event.timestamp, json.loads(str(event.fields["data"]))))
    start = max(i for i, e in enumerate(entries) if e.name in {"proposed", "corrected"})
    goal = Goal(**entries[start].data["goal"])
    # Only a new task can reset the lifetime budget. Corrections retire all derived facts.
    used = sum(e.name == "reserved" for e in entries)
    approved = 0
    verified = False
    hypothesis = stop = review = ""
    observation = None
    evaluation = None
    history: list[Evidence] = []
    for entry in entries[start + 1 :]:
        data = entry.data
        if entry.name == "approved":
            approved = entry.revision
        elif entry.name == "observed":
            observation = goal.experiment.observation(**data["result"])
        elif entry.name == "designed" and entry.at < goal.expires:
            hypothesis = data["hypothesis"]
            history.append(
                Evidence("design", "meets_threshold", Support.INFERRED, entry.at, goal.expires)
            )
        elif entry.name == "evaluated":
            evaluation = goal.experiment.evaluation(**data["result"])
        elif entry.name == "verified":
            verified = data["result"] is True
        elif entry.name == "learned":
            recorded = dict(data["evidence"])
            recorded["status"] = Support(recorded["status"])
            history.append(Evidence(**recorded))
            review = data["review"]
        elif entry.name == "reviewed":
            review = data["review"]
        if data.get("stop"):
            stop = data["stop"]
    if not goal.compatible:
        stop = stop or "version_changed"
        if review == "pending":
            review = "stale"
    if now >= goal.expires:
        stop = stop or "expired"
        if review == "pending":
            review = "expired"
    return AgendaItem(
        events[0].task_id,
        len(events),
        goal,
        approved,
        used,
        observation,
        hypothesis,
        evaluation,
        verified,
        assess(history, now),
        stop,
        review,
        tuple(entries),
    )


def budget(goal: Goal) -> dict[str, int]:
    return {
        "max_calls": goal.calls,
        "wall_seconds": goal.calls * SECONDS,
        "cpu_seconds_per_call": 2,
        "model_rounds": 0,
        "gpu": 0,
        "network": 0,
        "writes": 0,
    }
