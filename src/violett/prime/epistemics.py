"""EPI-001. A transient, source-linked view over one scoped claim's history."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

from .memory import Note


class Support(StrEnum):
    UNKNOWN = "unknown"
    ASSUMED = "assumed"
    INFERRED = "inferred"
    SIMULATED = "simulated"
    VERIFIED = "verified"
    DISPUTED = "disputed"


@dataclass(frozen=True)
class Evidence:
    source: str
    value: str
    status: Support
    observed: float
    expires: float | None = None
    confidence: float = 0
    replaces: str = ""

    def __post_init__(self) -> None:
        if (
            not self.source
            or not self.value
            or not isinstance(self.status, Support)
            or not isfinite(self.observed)
            or not 0 <= self.confidence <= 1
            or self.expires is not None
            and (not isfinite(self.expires) or self.expires <= self.observed)
            or self.replaces
            and self.status is not Support.VERIFIED
        ):
            raise ValueError("Invalid evidence")


@dataclass(frozen=True)
class Belief:
    status: Support
    sources: tuple[str, ...]
    value: str = ""
    confidence: float = 0
    observed: float | None = None
    expires: float | None = None
    version: int = 1


def assess(history: Iterable[Evidence], now: float) -> Belief:
    """Call with one owner's single-valued claim. Only a trusted check may issue VERIFIED."""
    visible = [e for e in history if e.observed <= now]
    # An expired correction must never resurrect the assertion it retired.
    # Stream order breaks ties for multiple observations in the same clock tick.
    retired: dict[str, tuple[float, int]] = {}
    for index, change in enumerate(visible):
        if change.replaces:
            cutoff = (change.observed, index)
            retired[change.replaces] = max(cutoff, retired.get(change.replaces, cutoff))
    active = [
        e
        for index, e in enumerate(visible)
        if (e.source not in retired or (e.observed, index) >= retired[e.source])
        and (e.expires is None or now < e.expires)
    ]
    sources = tuple(sorted({e.source for e in active}))
    if not active:
        return Belief(Support.UNKNOWN, ())
    if any(e.status is Support.DISPUTED for e in active) or len({e.value for e in active}) > 1:
        return Belief(Support.DISPUTED, sources)
    # Repetition supplies neither independent confirmation nor additional confidence.
    best = max(active, key=lambda e: (list(Support).index(e.status), e.confidence, e.observed))
    return Belief(best.status, sources, best.value, best.confidence, best.observed, best.expires)


def memory_support(note: Note) -> Support:
    """An explicit note verifies what its author recorded, not the truth of the assertion."""
    if note.kind == "conflict":
        return Support.DISPUTED
    if note.inferred or note.kind in ("analogy", "association"):
        return Support.INFERRED
    return Support.ASSUMED
