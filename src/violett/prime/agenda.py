"""AUT-001. Rebuild a private investigation from a PRIME task's versioned events."""

import json
from dataclasses import InitVar, asdict, dataclass, field
from math import isfinite
from typing import Any

from .attention import Action, Offer
from .epistemics import Belief, Evidence, Support, assess
from .experiment_families import RETRIEVAL, Evaluation, ExperimentFamily, Observation, family
from .sandbox import SECONDS
from .work import Event

# Existing schema-1 retrieval goals predate a family discriminator.
VERSION = RETRIEVAL.version
# Schema-1 default selections were implicit. Never consult a newer registry for them.
_LEGACY_DEFAULT = {("retrieval", 1): "verified_first", ("context", 1): "pack_pairs"}


@dataclass(frozen=True)
class Goal:
    seed: int
    expires: float
    value: float = 1.0
    calls: int = 4
    control: str = ""
    dataset_version: int = VERSION
    family: str = RETRIEVAL.name
    candidate: str = field(init=False)
    _recorded: InitVar[str | None] = None

    def __post_init__(self, _recorded: str | None) -> None:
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
            or type(self.family) is not str
            or type(self.dataset_version) is not int
            or self.dataset_version < 1
        ):
            raise ValueError("Invalid synthetic investigation goal")
        if _recorded is None:
            options = self.experiment.candidates
            if self.control and self.control not in options[1:]:
                raise ValueError("Invalid synthetic investigation control")
            _recorded = self.control or options[0]
        object.__setattr__(self, "candidate", _recorded)

    @classmethod
    def restore(cls, record: dict[str, Any]) -> "Goal":
        # A retired family or control is still valid history. Only compatible goals may run.
        values = dict(record)
        key = (values.setdefault("family", "retrieval"), values.setdefault("dataset_version", 1))
        selected = values.pop("candidate", values.get("control") or _LEGACY_DEFAULT.get(key, ""))
        return cls(**values, _recorded=selected if type(selected) is str else "")

    @property
    def experiment(self) -> ExperimentFamily:
        return family(self.family)

    @property
    def compatible(self) -> bool:
        try:
            current = self.experiment
        except ValueError:
            return False
        return (
            current.name == self.family
            and self.dataset_version == (VERSION if current is RETRIEVAL else current.version)
            and self.candidate in current.candidates
            and (not self.control or self.control == self.candidate)
        )

    def approval(self, revision: int) -> dict[str, object]:
        return {
            **asdict(self),
            "scope": f"synthetic_{self.family}_only",
            "goal_revision": revision,
        }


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


def _matches(goal: Goal, proposal: Entry, approval: Entry) -> bool:
    expected = goal.approval(proposal.revision)
    if "candidate" not in proposal.data["goal"] and "family" not in approval.data:
        # Original approvals recorded the cursor immediately before approval, including
        # any intervening attention events. Family and version come from that goal.
        expected = {k: expected[k] for k in ("scope", "expires", "candidate")}
        expected["goal_revision"] = approval.revision - 1
    return approval.data == expected and all(
        type(approval.data[k]) is type(v) for k, v in expected.items()
    )


def _matches_conclusion(goal: Goal, score: Evaluation, data: dict[str, Any]) -> bool:
    proposal = data.get("proposal")
    if data["evidence"]["source"] != score.result_digest:
        return False
    if not score.passed:
        return proposal is None and data["review"] == "archived"
    return (
        isinstance(proposal, dict)
        and proposal.get("family", "retrieval") == goal.family
        and proposal.get("candidate") == goal.candidate
        and proposal.get("base") == goal.experiment.baseline
        and proposal.get("dataset") == score.dataset_digest
        and proposal.get("verification") == score.result_digest
    )


def project(events: list[Event], now: float) -> AgendaItem:
    if not events or events[-1].name == "erased":
        raise LookupError("Investigation unavailable")
    entries = []
    for i, event in enumerate(events, 1):
        if (
            event.task_id != events[0].task_id
            or event.fields.get("version") != 1
            or event.fields.get("revision") != i
        ):
            raise ValueError("Unsupported agenda revision")
        entries.append(Entry(i, event.name, event.timestamp, json.loads(str(event.fields["data"]))))
    start = max(i for i, e in enumerate(entries) if e.name in {"proposed", "corrected"})
    proposal = entries[start]
    goal = Goal.restore(proposal.data["goal"])
    # Only a new task can reset the lifetime budget. Corrections retire all derived facts.
    used = sum(e.name == "reserved" for e in entries)
    changes = entries[start + 1 :]
    approvals = [e for e in changes if e.name == "approved"]
    inactive = "" if goal.compatible else "version_changed"
    if not inactive:
        spec = goal.experiment
        if (
            proposal.data.get("question", spec.question) != spec.question
            or proposal.data.get("criteria", spec.criteria) != spec.criteria
        ):
            inactive = "version_changed"
    if approvals and (len(approvals) != 1 or not _matches(goal, proposal, approvals[0])):
        inactive = inactive or "approval_mismatch"
    approved = approvals[0].revision if approvals and not inactive else 0
    verified = False
    hypothesis = stop = review = ""
    observation = None
    evaluation = None
    history: list[Evidence] = []
    for entry in changes:
        data = entry.data
        if data.get("stop"):
            stop = data["stop"]
        if entry.name in ("learned", "reviewed"):
            review = data["review"]
        # Retain raw receipts in the trace without loading retired response schemas.
        if inactive or not approved or entry.revision <= approved:
            continue
        # Older workers could resolve a different default after approval. Validate each
        # persisted result against the pinned experiment before trusting verification.
        spec = goal.experiment
        try:
            if entry.name in ("observed", "evaluated", "verified"):
                if data.get("family", "retrieval") != goal.family:
                    inactive = "approval_mismatch"
                    continue
            if entry.name == "observed":
                observation = spec.observation(**data["result"])
                if not spec.accepts("observe", goal.seed, "", observation):
                    inactive = "approval_mismatch"
            elif entry.name == "designed":
                if (
                    not observation
                    or data["candidate"] != goal.candidate
                    or data["baseline"] != spec.baseline
                    or data["criteria"] != spec.criteria
                    or data["hypothesis"] != spec.hypothesis(goal.candidate)
                    or entry.at >= goal.expires
                ):
                    inactive = "approval_mismatch"
                    continue
                hypothesis = data["hypothesis"]
                history.append(
                    Evidence("design", "meets_threshold", Support.INFERRED, entry.at, goal.expires)
                )
            elif entry.name == "evaluated":
                evaluation = spec.evaluation(**data["result"])
                if not hypothesis or not spec.accepts(
                    "evaluate", goal.seed, goal.candidate, evaluation
                ):
                    inactive = "approval_mismatch"
                verified = False
            elif entry.name == "verified":
                verified = evaluation is not None and data["result"] is True
                if not verified:
                    inactive = "approval_mismatch"
            elif entry.name == "learned":
                if (
                    not verified
                    or not evaluation
                    or not _matches_conclusion(goal, evaluation, data)
                ):
                    inactive = "approval_mismatch"
                    continue
                recorded = dict(data["evidence"])
                recorded["status"] = Support(recorded["status"])
                history.append(Evidence(**recorded))
        except (KeyError, TypeError, ValueError):
            inactive = "approval_mismatch"
    if inactive:
        approved = 0
        verified = False
        observation = evaluation = None
        hypothesis = ""
        history.clear()
        stop = stop or inactive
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
