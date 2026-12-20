"""Explicitly authorized lifecycle and deterministic retrieval over existing memory."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from .context_priority import rank_notes
from .knowledge import KnowledgeMemory
from .memory import Note, _check_project
from .types import BrainRequest, UserContext

MEMORY_TYPES = frozenset(
    {
        "episode",
        "episodic",
        "preference",
        "project",
        "instruction",
        "fact",
        "inference",
        "correction",
        "time_sensitive",
        "procedure",
        "goal",
        "decision",
        "commitment",
    }
)


@dataclass(frozen=True)
class Candidate:
    note: Note
    key: str = ""
    confidence: float = 1.0
    importance: int = 2
    durable: bool = True
    valid_from: float | None = None
    valid_until: float | None = None

    def __post_init__(self) -> None:
        if (
            self.note.kind not in MEMORY_TYPES
            or type(self.importance) is not int
            or not 1 <= self.importance <= 3
        ):
            raise ValueError("Invalid memory type or importance")
        if type(self.durable) is not bool:
            raise ValueError("Invalid durability")
        if self.note.inferred and self.note.supersedes:
            raise ValueError("Inferences cannot supersede confirmed records")
        if self.note.kind == "inference" and not self.note.inferred:
            raise ValueError("Inferences cannot be confirmed facts")


@dataclass(frozen=True)
class Assessment:
    state: str
    duplicates: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()


def _normalized(text: str) -> str:
    return " ".join(text.casefold().split())


class MemoryLifecycle:
    """Trusted host facade. A model proposal cannot manufacture write authorization."""

    policy_id = "phase-f-memory-v1"

    def __init__(self, memory: KnowledgeMemory):
        self.memory = memory

    @staticmethod
    def extract(
        user: UserContext, text: str, *, source: str, kind: str = "fact", key: str = ""
    ) -> Candidate:
        """Extract only a direct remember instruction, never arbitrary conversation."""
        prefix = "remember:"
        if not text.casefold().startswith(prefix) or not text[len(prefix) :].strip():
            raise ValueError("Explicit remember instruction required")
        body = text[len(prefix) :].strip()
        identity = sha256(f"{user.uid}\0{user.project}\0{source}\0{body}".encode()).hexdigest()[:24]
        return Candidate(
            Note(
                f"memory-{identity}", kind, body, source, user.project, inferred=kind == "inference"
            ),
            key,
        )

    async def assess(self, user: UserContext, candidate: Candidate) -> Assessment:
        if user.project and user.project != candidate.note.project:
            raise PermissionError("Mismatched project")
        duplicates, conflicts = [], []
        for row in await self.memory.review(user):
            if row.note.project != candidate.note.project:
                continue
            if _normalized(row.note.text) == _normalized(candidate.note.text):
                duplicates.append(row.note.id)
            elif (
                candidate.key
                and row.key == candidate.key
                and row.note.id != candidate.note.supersedes
            ):
                conflicts.append(row.note.id)
        return Assessment(
            "duplicate" if duplicates else "conflict" if conflicts else "new",
            tuple(duplicates),
            tuple(conflicts),
        )

    async def propose(
        self,
        user: UserContext,
        candidate: Candidate,
        *,
        authorized: bool = False,
        autonomous: bool = False,
    ) -> Assessment:
        if authorized is not True:
            raise PermissionError("Memory write approval required")
        if autonomous and not self.select(candidate):
            return Assessment("not_selected")
        review = await self.assess(user, candidate)
        if review.duplicates:
            return review
        await self.memory.propose(
            user,
            candidate.note,
            key=candidate.key,
            confidence=candidate.confidence,
            valid_from=candidate.valid_from,
            valid_until=candidate.valid_until,
        )
        return Assessment("staged", conflicts=review.conflicts)

    @staticmethod
    def select(candidate: Candidate) -> bool:
        """Transparent relevance baseline, not a claim of learned memory formation."""
        return (
            candidate.durable
            and candidate.importance >= 2
            and candidate.note.kind in {"project", "preference", "instruction"}
            and not candidate.note.inferred
        )

    async def approve(self, user: UserContext, note_id: str, *, authorized: bool = False) -> None:
        if authorized is not True:
            raise PermissionError("Memory review approval required")
        await self.memory.approve(user, note_id)

    async def retire(self, user: UserContext, note_id: str, *, authorized: bool = False) -> None:
        if authorized is not True:
            raise PermissionError("Memory retirement approval required")
        await self.memory.retire(user, note_id)

    async def delete(self, user: UserContext, note_id: str, *, authorized: bool = False) -> None:
        if authorized is not True:
            raise PermissionError("Memory deletion approval required")
        await self.memory.delete(user, note_id)


class PrioritizedMemory:
    """Opt-in ranking adapter; delegates ownership, revision and active-claim resolution."""

    def __init__(self, memory: Any, *, enabled: bool = True, limit: int = 16):
        if type(enabled) is not bool or type(limit) is not int or not 1 <= limit <= 64:
            raise ValueError("Invalid retrieval policy")
        self.memory, self.enabled, self.limit = memory, enabled, limit

    async def revision(self, user: UserContext, request: BrainRequest) -> str:
        _check_project(user, request)
        method = getattr(self.memory, "revision", None)
        return await method(user, request) if method else ""

    async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]:
        _check_project(user, request)
        notes = await self.memory.retrieve(user, request)
        ranked = tuple(r.note for r in rank_notes(notes, request)) if self.enabled else notes
        return ranked[: self.limit]
