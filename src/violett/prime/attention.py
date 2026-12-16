"""AUT-002. Rank host-created offers on a single event. No dispatch authority here."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


class Action(StrEnum):
    RESPOND = "respond"
    RETRIEVE = "retrieve"
    VERIFY = "verify"
    INVESTIGATE = "investigate"
    EXPERIMENT = "experiment"
    CONSOLIDATE = "consolidate"
    DEFER = "defer"
    APPROVAL = "request_approval"
    IDLE = "idle"


@dataclass(frozen=True)
class Offer:
    task_id: str
    action: Action
    value: float
    gap: float
    progress: float
    urgency: float
    cost: float
    ready: bool = True

    def __post_init__(self) -> None:
        estimates = self.value, self.gap, self.progress, self.urgency, self.cost
        if (
            not self.task_id
            or not isinstance(self.action, Action)
            or any(type(n) not in (int, float) or not 0 <= n <= 1 for n in estimates)
        ):
            raise ValueError("Invalid agenda offer")


@dataclass(frozen=True)
class Decision:
    task_id: str
    action: Action
    reason: str
    scores: tuple[tuple[str, float], ...]


class Attention:
    version = 1

    def select(
        self, offers: Sequence[Offer], *, busy: bool = False, quiet: bool = False
    ) -> Decision:
        # Value at risk times chance of progress, discounted for low information gain.
        scores = tuple(
            (
                o.task_id,
                round(
                    o.value * o.progress * (0.4 + 0.6 * o.gap + 0.4 * o.urgency) - 0.35 * o.cost, 6
                ),
            )
            for o in offers
        )
        for o in offers:
            if o.action is Action.RESPOND and o.ready:
                return Decision(o.task_id, o.action, "interactive", scores)
        if not offers:
            return Decision("", Action.IDLE, "empty", scores)
        if quiet or busy:
            return Decision("", Action.DEFER, "quiet" if quiet else "busy", scores)
        ready = [(o, score) for o, (_, score) in zip(offers, scores) if o.ready]
        if not ready:
            return Decision("", Action.DEFER, "dependency", scores)
        chosen, best = max(ready, key=lambda pair: pair[1])
        if best <= 0:
            return Decision("", Action.IDLE, "cost", scores)
        return Decision(chosen.task_id, chosen.action, "expected_progress", scores)
