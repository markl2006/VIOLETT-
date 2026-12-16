"""Small-corpus local retrieval with transient lexical and cosine indexes."""

import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256

from .memory import Note
from .types import Sensitivity

_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "can",
        "could",
        "did",
        "do",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "our",
        "the",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "why",
        "with",
        "would",
        "you",
    ]
)
# Transparent local concept features, not a pretrained language model.
_GROUPS = (
    ("delay", "delays", "latency", "lag"),
    ("delivery", "shipping", "shipment"),
    ("price", "cost", "expense"),
    ("storage", "disk", "persistence"),
    ("energy", "power", "electricity"),
    ("speed", "performance", "throughput"),
    ("limit", "constraint", "restriction"),
    ("failure", "fault", "error"),
    ("cooling", "thermal", "heat"),
    ("reduce", "decrease", "lower"),
    ("goal", "objective", "target"),
    ("backup", "snapshot", "restore"),
)
_CONCEPT = {term: group[0] for group in _GROUPS for term in group}


def _terms(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold())) - _STOP


@dataclass(frozen=True)
class Record:
    note: Note
    key: str = ""
    confidence: float = 1.0
    valid_from: float = 0
    valid_until: float | None = None
    approved: float | None = None
    match_text: str = ""  # Query-only terms for a conflict. Never sent to the model.


class LocalSearch:
    """Average optional host-provided word embeddings, or use sparse local features."""

    def __init__(self, use_vectors: bool, word_vectors: Mapping[str, Sequence[float]] | None):
        self.enabled = use_vectors
        self.words = {k.casefold(): tuple(v) for k, v in (word_vectors or {}).items()}
        if self.words and (
            len({len(v) for v in self.words.values()}) != 1
            or any(not v or not all(map(math.isfinite, v)) for v in self.words.values())
        ):
            raise ValueError("Expected fixed-width finite word vectors")

    def vector(self, words: set[str]) -> dict[str, float]:
        if not self.enabled:
            return {}
        features: defaultdict[str, float] = defaultdict(float)
        for word in sorted(words):
            if word in self.words:
                for i, value in enumerate(self.words[word]):
                    features[f"v{i}"] += value
            else:
                features["c:" + _CONCEPT.get(word, word)] += 2
                for i in range(len(word) - 2):
                    features["g:" + word[i : i + 3]] += 0.25
        norm = math.sqrt(sum(v * v for v in features.values()))
        return {key: v / norm for key, v in features.items()} if norm else {}

    def score(
        self, query: str, records: Sequence[Record], now: float, *, pin: bool = True
    ) -> dict[str, float]:
        words = _terms(query)
        vector = self.vector(words)
        scores = {}
        for row in records:
            note = row.note
            tokens = _terms(f"{note.id} {row.key} {note.text} {row.match_text}")
            lexical = len(tokens & words) / max(len(words), 1)
            embedding = self.vector(tokens)
            cosine = sum(weight * embedding.get(k, 0) for k, weight in vector.items())
            exact = query == note.id
            pinned = note.kind in {"preference", "goal"} and not note.inferred
            if not (exact or lexical or cosine >= 0.22 or (pin and (pinned or note.supersedes))):
                continue
            recency = 1 / (1 + max(0, now - (row.approved or 0)) / (30 * 86400))
            scores[note.id] = (
                10 * exact
                + 2 * (note.kind == "conflict" or bool(note.supersedes))
                + 0.6 * lexical
                + 0.4 * cosine
                + 0.12 * row.confidence
                + 0.08 * recency
                + 0.10 * (not note.inferred)
            )
        return scores


def resolve(records: Sequence[Record]) -> list[Record]:
    """A claim key denotes a single-valued property in one project."""
    groups: dict[tuple[str, str], list[Record]] = defaultdict(list)
    resolved = []
    for row in records:
        if row.key:
            groups[row.note.project, row.key].append(row)
        else:
            resolved.append(row)
    for (project, key), rows in groups.items():
        confirmed = [r for r in rows if not r.note.inferred]
        choices = confirmed or rows
        if len({" ".join(r.note.text.casefold().split()) for r in choices}) == 1:
            best = max(
                choices, key=lambda r: (bool(r.note.supersedes), r.confidence, r.approved or 0)
            )
            sensitivity = max(r.note.sensitivity for r in choices)
            resolved.append(replace(best, note=replace(best.note, sensitivity=sensitivity)))
            continue
        ids = sorted(r.note.id for r in choices)
        digest = sha256(repr(ids).encode()).hexdigest()[:24]
        sources = ", ".join(r.note.source for r in choices[:3])
        conflict = Note(
            f"conflict-{digest}",
            "conflict",
            f"Unresolved conflict about {key}. Ask which record is current. Sources: {sources}",
            choices[0].note.source,
            project,
            Sensitivity.P2,
            inferred=True,
        )
        terms = " ".join(f"{r.note.id} {r.note.text}" for r in choices)
        resolved.append(Record(conflict, key, match_text=terms))
    return resolved


def compact(note: Note, query: str, budget: int = 1200) -> Note:
    """Extract a bounded excerpt from long records and keep the original reference."""
    if len(note.text.encode()) <= budget or query == note.id or note.supersedes:
        return note
    words = _terms(query)
    lines = re.split(r"\n+|(?<=[.!?])\s+", note.text)
    if note.kind not in {"analogy", "association", "conflict"}:
        lines.sort(key=lambda line: len(words & _terms(line)), reverse=True)
    text = " ".join(dict.fromkeys(lines)).encode()[: budget - 6].decode("utf-8", "ignore")
    return replace(note, text=text + " […]")
