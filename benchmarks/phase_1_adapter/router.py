"""Nearest training task routing for Phase 1 family adapters."""

import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from math import fsum, log, sqrt
from pathlib import Path

from violett.prime.gate import load_fixtures

TRAIN_SETS = (
    ("fixtures_train", 10),
    ("fixtures_train_v2", 30),
    ("fixtures_train_v3", 40),
    ("fixtures_train_v4", 40),
    ("fixtures_train_v5", 60),
)
FAMILIES = ("memory", "planning", "reasoning", "robustness", "tools")
THRESHOLD = 0.30
_WORDS = re.compile(r"(?u)\b\w\w+\b")
Vector = dict[str, float]


@dataclass(frozen=True)
class Vectorizer:
    """Default word TF-IDF with smoothed IDF and unit-length sparse rows."""

    idf: Vector

    @classmethod
    def fit(cls, tasks: list[str]) -> "Vectorizer":
        frequencies: Counter[str] = Counter()
        for task in tasks:
            frequencies.update(set(_WORDS.findall(task.lower())))
        return cls(
            {word: 1 + log((1 + len(tasks)) / (1 + count)) for word, count in frequencies.items()}
        )

    def transform(self, task: str) -> Vector:
        counts = Counter(_WORDS.findall(task.lower()))
        weights = {w: n * self.idf[w] for w, n in counts.items() if w in self.idf}
        norm = sqrt(fsum(weight * weight for weight in weights.values()))
        return {w: weight / norm for w, weight in weights.items()}


@dataclass(frozen=True)
class Router:
    vectorizer: Vectorizer
    matrix: tuple[Vector, ...]
    labels: tuple[str, ...]

    def route(self, task: str) -> tuple[str, float]:
        query = self.vectorizer.transform(task)
        if not query:
            return "base", 0.0
        # With normalized rows this dot product is cosine similarity. The first
        # row wins ties in training-set order, then lexicographic filename order.
        best = 0.0
        label = "base"
        for row, family in zip(self.matrix, self.labels, strict=True):
            similarity = fsum(row.get(w, 0.0) * weight for w, weight in query.items())
            if similarity > best:
                best, label = similarity, family
        return (label if best >= THRESHOLD else "base"), min(1.0, best)


@cache
def build_router() -> Router:
    """Fit once per worker and retain the vectorizer, training matrix and labels."""
    root = Path(__file__).resolve().parent
    fixtures = []
    for name, count in TRAIN_SETS:
        directory = root / name
        if directory.resolve() != directory or any(
            p.is_symlink() for p in directory.glob("*.json")
        ):
            raise ValueError(f"Redirected router training path: {name}")
        group = load_fixtures(directory)
        if Counter(f.family for f in group) != dict.fromkeys(FAMILIES, count // len(FAMILIES)):
            raise ValueError(f"Unexpected router training set: {name}")
        fixtures.extend(group)
    tasks = [f.task for f in fixtures]
    if any(not f.id.startswith("train-") for f in fixtures) or len(set(tasks)) != len(tasks):
        raise ValueError("Expected unique Phase 1 training tasks")
    vectorizer = Vectorizer.fit(tasks)
    return Router(
        vectorizer,
        tuple(vectorizer.transform(task) for task in tasks),
        tuple(f.family for f in fixtures),
    )


def route(task: str) -> tuple[str, float]:
    return build_router().route(task)
