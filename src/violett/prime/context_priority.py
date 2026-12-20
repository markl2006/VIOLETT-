"""Deterministic, inspectable relevance ranking without authority promotion."""

from dataclasses import dataclass

from .knowledge_search import _terms
from .memory import Note
from .types import BrainRequest


@dataclass(frozen=True)
class RankedNote:
    note: Note
    factors: tuple[tuple[str, float], ...]
    score: float


def rank_notes(notes: tuple[Note, ...], request: BrainRequest) -> tuple[RankedNote, ...]:
    """Transparent evidence relevance. Similarity never promotes truth or authority."""
    query = _terms(request.text)
    ranked = []
    for index, note in enumerate(notes):
        if note.project not in ("", request.project):
            continue
        factors = (
            ("correction", float(bool(note.supersedes))),
            ("conflict", float(note.kind == "conflict")),
            ("exact_id", float(request.text == note.id)),
            ("overlap", len(query & _terms(note.text + " " + note.kind)) / max(1, len(query))),
            ("project", float(bool(request.project) and note.project == request.project)),
            ("confirmed", float(not note.inferred)),
        )
        weights = (4, 4, 5, 3, 0.5, 0.25)
        score = sum(weight * factor[1] for weight, factor in zip(weights, factors, strict=True))
        ranked.append((score, -index, RankedNote(note, factors, score)))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return tuple(item[2] for item in ranked)

