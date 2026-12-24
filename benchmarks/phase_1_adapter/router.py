"""Select a Phase 1 family from training text, falling back to the base model."""

import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from math import fsum, log, sqrt
from pathlib import Path
from typing import Any

from violett.prime.gate import load_fixtures

TRAIN_SETS = (
    ("fixtures_train", 10),
    ("fixtures_train_v2", 30),
    ("fixtures_train_v3", 40),
    ("fixtures_train_v4", 40),
    ("fixtures_train_v5", 60),
    ("fixtures_train_v6", 50),
    ("fixtures_train_v7", 750),
)
FAMILIES = ("memory", "planning", "reasoning", "robustness", "tools")
THRESHOLD = 0.30
MIN_PROBABILITY = 0.45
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


@dataclass(frozen=True)
class LogisticRouter:
    """Word and character TF-IDF with independent confidence and similarity checks."""

    vectorizer: Any
    matrix: Any
    labels: tuple[str, ...]
    classifier: Any

    def route(self, task: str) -> tuple[str, float]:
        query = self.vectorizer.transform([task])
        probabilities = self.classifier.predict_proba(query)[0]
        best = probabilities.argmax()
        confidence = float(probabilities[best])
        # The combined training vectors and query are L2-normalized.
        similarity = float((self.matrix @ query.T).max())
        if confidence < MIN_PROBABILITY or similarity < THRESHOLD:
            return "base", confidence
        return str(self.classifier.classes_[best]), confidence


def _training_rows(root: Path) -> tuple[list[str], tuple[str, ...]]:
    """Read only named training sets. Some deployments have fewer versions."""
    fixtures = []
    for name, count in TRAIN_SETS:
        directory = root / name
        if not directory.exists():
            continue
        if directory.resolve() != directory or any(
            p.is_symlink() for p in directory.glob("*.json")
        ):
            raise ValueError(f"Redirected router training path: {name}")
        group = load_fixtures(directory)
        if Counter(f.family for f in group) != dict.fromkeys(FAMILIES, count // len(FAMILIES)):
            raise ValueError(f"Unexpected router training set: {name}")
        fixtures.extend(group)
    tasks = [f.task for f in fixtures]
    if (
        not tasks
        or any(not f.id.startswith("train-") for f in fixtures)
        or len(set(tasks)) != len(tasks)
    ):
        raise ValueError("Expected unique Phase 1 training tasks")
    return tasks, tuple(f.family for f in fixtures)


@cache
def build_router() -> LogisticRouter | Router:
    """Fit lazily once per process. Lab also works without the optional sklearn stack."""
    tasks, labels = _training_rows(Path(__file__).resolve().parent)
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline, make_union
        from sklearn.preprocessing import Normalizer
    except ImportError:
        words = Vectorizer.fit(tasks)
        return Router(words, tuple(words.transform(task) for task in tasks), labels)

    # Drop rare IDs and the near-universal reply instruction. Relative counts
    # preserve useful ngrams on deployments with fewer training sets.
    features = make_pipeline(
        make_union(
            TfidfVectorizer(ngram_range=(1, 2), min_df=0.02, max_df=0.95),
            TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=0.02, max_df=0.95),
        ),
        Normalizer(),
    )
    matrix = features.fit_transform(tasks)
    classifier = LogisticRegression(solver="saga", random_state=42, max_iter=1000)
    # Preserve the same regularization across sklearn's C -> alpha rename.
    if hasattr(classifier, "alpha"):
        classifier.set_params(alpha=0.1)
    else:
        classifier.set_params(C=10)
    classifier.fit(matrix, labels)
    return LogisticRouter(features, matrix, labels, classifier)


def route(task: str) -> tuple[str, float]:
    return build_router().route(task)
