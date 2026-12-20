"""Deterministic measurement gate for VIOLETT benchmarks. Pure function of output vs. fixture. No LLM judge. Paired per user."""

import json
import pathlib
import random
from dataclasses import dataclass, field


@dataclass
class Fixture:
    id: str
    family: str
    task: str
    expected: str
    metadata: dict = field(default_factory=dict)


@dataclass
class GateResult:
    passed: bool
    score_baseline: float
    score_candidate: float
    delta: float
    p_value: float
    n_fixtures: int
    per_fixture: list


def score(output, expected):
    return 1.0 if (output or "").strip() == (expected or "").strip() else 0.0


def paired_sign_flip(baseline, candidate, n_perm=10000, seed=0):
    diffs = [c - b for b, c in zip(baseline, candidate)]
    n = len(diffs)
    if n == 0 or all(d == 0 for d in diffs):
        return 1.0
    observed = sum(diffs) / n
    rng = random.Random(seed)
    hits = 0
    for _ in range(n_perm):
        s = [1 if rng.random() < 0.5 else -1 for _ in range(n)]
        if sum(a * b for a, b in zip(s, diffs)) / n >= observed:
            hits += 1
    return hits / n_perm


def gate(fixtures, baseline_fn, candidate_fn, alpha=0.05):
    base, cand, per = [], [], []
    for f in fixtures:
        b = score(baseline_fn(f), f.expected)
        c = score(candidate_fn(f), f.expected)
        base.append(b)
        cand.append(c)
        per.append({"id": f.id, "family": f.family, "baseline": b, "candidate": c})
    p = paired_sign_flip(base, cand)
    delta = (sum(cand) / len(cand)) - (sum(base) / len(base))
    return GateResult(
        passed=(delta > 0 and p < alpha),
        score_baseline=sum(base) / len(base),
        score_candidate=sum(cand) / len(cand),
        delta=delta,
        p_value=p,
        n_fixtures=len(fixtures),
        per_fixture=per,
    )


def load_fixtures(directory):
    fixtures = []
    for p in sorted(pathlib.Path(directory).glob("*.json")):
        fixtures.append(Fixture(**json.loads(p.read_text())))
    return fixtures
