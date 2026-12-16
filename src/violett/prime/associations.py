"""One-hop, owner-reviewed links. No relationship is executable authority."""

from dataclasses import dataclass, replace
from enum import StrEnum
from hashlib import sha256

from .memory import Note
from .types import Sensitivity


class Relation(StrEnum):
    PREFERS = "prefers"
    HAS_GOAL = "has_goal"
    DEPENDS_ON = "depends_on"
    CONSTRAINS = "constrains"
    DOCUMENTS = "documents"
    EXPLAINS = "explains"
    PRODUCED = "produced"
    VALIDATES = "validates"
    RELATED = "related"
    TRANSFER = "transfer"


class Support(StrEnum):
    VERIFIED = "verified"
    SUPPORTED = "supported"
    HYPOTHESIS = "hypothesis"
    ANALOGY = "analogy"


@dataclass(frozen=True)
class Edge:
    origin: str
    target: str
    relation: Relation
    support: Support
    source: str
    created: float
    valid_until: float | None = None

    def validate(self, origin: Note, target: Note) -> None:
        if origin.id == target.id:
            raise ValueError("Self-link")
        if not isinstance(self.relation, Relation) or not isinstance(self.support, Support):
            raise TypeError("Unknown relationship or support level")
        if self.support is Support.VERIFIED and (origin.inferred or target.inferred):
            raise ValueError("Cannot verify an inference through a link")
        if self.relation is Relation.TRANSFER:
            if (
                self.support is not Support.ANALOGY
                or origin.kind != "method"
                or origin.inferred
                or target.inferred
                or not origin.project
                or not target.project
                or origin.project == target.project
                or target.kind not in {"concept", "goal", "constraint", "project", "principle"}
            ):
                raise ValueError(
                    "Transfer requires a reviewed method and a distinct target project"
                )
        elif origin.project != target.project:
            raise ValueError("Cross-project links require explicit method transfer")

    def hint(self, origin: Note, target: Note, seed: str) -> Note | None:
        """Only the target can retrieve a transferred method. Paths never chain."""
        if self.relation is Relation.TRANSFER and seed != target.id:
            return None
        other = origin if seed == target.id else target
        if self.support is Support.VERIFIED:
            return other
        analogy = self.support is Support.ANALOGY
        warning = (
            "Analogy only. Verify applicability before use."
            if analogy
            else (f"Unverified {self.support.value} ({self.relation.value}).")
        )
        key = sha256(f"{origin.id}/{self.relation}/{target.id}".encode()).hexdigest()[:24]
        return replace(
            other,
            id=f"link-{key}",
            kind="analogy" if analogy else "association",
            project=target.project,
            inferred=True,
            supersedes="",
            sensitivity=Sensitivity.P2,
            source=self.source,
            text=f"{warning} {other.text}",
        )
