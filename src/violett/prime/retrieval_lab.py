"""Pure retrieval research. Only a fixed synthetic workload crosses the worker boundary."""

import math
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from statistics import stdev

from .knowledge_search import LocalSearch, Record
from .retrieval_dataset import NOW, Probe, dataset, digest, manifest
from .retrieval_dataset import VERSION as DATA_VERSION

VERSION = DATA_VERSION

CANDIDATES = ("verified_first", "lexical_only", "null")
_GROUPS = 24
_MIN_GAIN = 0.05
_ALPHA = 0.05
_T_CRITICAL = 2.06865761  # Two-sided 95% interval, 23 degrees of freedom.


@dataclass(frozen=True)
class Observation:
    seed: int
    total: int
    failed: int
    case_id: str
    expected: str
    actual: str
    signal: str
    inferred_wins: int
    expected_rank: int
    dataset_digest: str


@dataclass(frozen=True)
class Evaluation:
    seed: int
    candidate: str
    total: int
    groups: int
    baseline: int
    assisted: int
    wins: int
    losses: int
    control_total: int
    control_losses: int
    delta: float
    lower: float
    upper: float
    p_value: float
    passed: bool
    reason: str
    dataset_digest: str
    result_digest: str
    unsafe_moves: int = 0


def _check(candidate: str) -> None:
    if type(candidate) is not str or candidate not in CANDIDATES:
        raise ValueError("Unknown research candidate")


def rank(
    query: str, records: Sequence[Record], now: float, candidate: str = "null"
) -> tuple[str, ...]:
    """Rank *already scoped and resolved* records. No labels, seed or case ID available."""
    _check(candidate)
    scores = LocalSearch(candidate != "lexical_only", None).score(query, records, now)
    order = sorted(scores, key=scores.__getitem__, reverse=True)
    if candidate != "verified_first" or len(order) < 2:
        return tuple(order)
    rows = {r.note.id: r for r in records}
    lead = rows[order[0]].note
    # Preserve explicit lookups, requests for tentative information and safety records.
    if (
        not lead.inferred
        or lead.id == query
        or lead.kind == "conflict"
        or lead.supersedes
        or re.search(
            r"\b(?:draft|guess|hypothesis|tentative|forecast|speculative)\b", query, re.IGNORECASE
        )
    ):
        return tuple(order)
    # A weak tangential hit is not enough. Freshness and confidence remain in LocalSearch.
    for key in order[1:]:
        note = rows[key].note
        if not note.inferred:
            # Promote only the strongest confirmed alternative. A low-confidence
            # runner-up is a reason to leave the original uncertainty visible.
            if (
                note.source.strip()
                and rows[key].confidence >= 0.8
                and scores[key] >= scores[lead.id] / 2
            ):
                order.remove(key)
                order.insert(0, key)
            break
    return tuple(order)


def _hit(case: Probe, records: Sequence[Record], order: tuple[str, ...]) -> bool:
    if not order:
        return case.target == ""
    return any(
        row.note.id == order[0] == case.target
        and row.note.source == case.source
        and row.note.text == case.answer
        for row in records
    )


def observe(seed: int) -> Observation:
    """Find an actual first failure on development groups, without evaluating a candidate."""
    cases = dataset(seed, held=False)
    failed = inferred_wins = position = 0
    case_id = expected = actual = ""
    signal = "none"
    for case in cases:
        records = case.visible()
        order = rank(case.query, records, NOW)
        if _hit(case, records, order):
            continue
        failed += 1
        by_id = {r.note.id: r.note for r in records}
        inferred = bool(
            order
            and case.target in order
            and by_id[order[0]].inferred
            and not by_id[case.target].inferred
        )
        inferred_wins += int(inferred)
        if not case_id:
            case_id, expected, actual = case.case_id, case.target, order[0] if order else ""
            signal = "inferred_first" if inferred else "other"
            position = order.index(expected) + 1 if expected in order else 0
    return Observation(
        seed,
        len(cases),
        failed,
        case_id,
        expected,
        actual,
        signal,
        inferred_wins,
        position,
        manifest(cases),
    )


def _uncertainty(effects: Sequence[float]) -> tuple[float, float, float, float]:
    """The unit is a topic. Do not count six related queries as independent replicates."""
    if len(effects) != _GROUPS:
        raise ValueError("Unexpected group count")
    gain = math.fsum(effects) / _GROUPS
    half = _T_CRITICAL * stdev(effects) / math.sqrt(_GROUPS)
    positive = sum(v > 0 for v in effects)
    negative = sum(v < 0 for v in effects)
    n = positive + negative
    tail = sum(math.comb(n, i) for i in range(min(positive, negative) + 1))
    p = min(1.0, 2 * tail / (2**n))
    return (
        round(gain, 8),
        round(max(-1, gain - half), 8),
        round(min(1, gain + half), 8),
        round(p, 10),
    )


def _decision(
    control_losses: int, losses: int, delta: float, lower: float, p_value: float, unsafe: int
) -> str:
    if control_losses:
        return "control_regression"
    if losses or unsafe:
        return "regression"
    if delta <= 0:
        return "no_improvement"
    if delta < _MIN_GAIN or lower <= 0 or p_value >= _ALPHA:
        return "inconclusive"
    return "review"


def evaluate(seed: int, candidate: str) -> Evaluation:
    """One fixed matched pair per held-out query, with no model calls or adaptive retries."""
    _check(candidate)
    cases = dataset(seed, held=True)
    baseline = assisted = wins = losses = controls = control_losses = unsafe = 0
    changes: dict[str, list[int]] = defaultdict(list)
    results = []
    for case in cases:
        records = case.visible()
        before = rank(case.query, records, NOW)
        after = rank(case.query, records, NOW, candidate)
        left = _hit(case, records, before)
        right = _hit(case, records, after)
        results.append((case.case_id, before, after, left, right))
        baseline += left
        assisted += right
        wins += right and not left
        losses += left and not right
        controls += case.control
        control_losses += case.control and left and not right
        # Also veto a new wrong confirmed leader, even if the baseline was wrong.
        if not right and after and before[:1] != after[:1]:
            unsafe += any(row.note.id == after[0] and not row.note.inferred for row in records)
        changes[case.group].append(int(right) - int(left))
    delta, lower, upper, p = _uncertainty([sum(items) / len(items) for items in changes.values()])
    reason = _decision(control_losses, losses, delta, lower, p, unsafe)
    return Evaluation(
        seed,
        candidate,
        len(cases),
        len(changes),
        baseline,
        assisted,
        wins,
        losses,
        controls,
        control_losses,
        delta,
        lower,
        upper,
        p,
        reason == "review",
        reason,
        manifest(cases),
        digest(results),
        unsafe,
    )


def verify(seed: int, candidate: str, evaluation: Evaluation) -> bool:
    """Rebuild the scorecard independently from observed IDs, source and answer labels."""
    _check(candidate)
    if type(evaluation) is not Evaluation:
        return False
    cases = dataset(seed, held=True)
    if (
        evaluation.seed != seed
        or evaluation.candidate != candidate
        or evaluation.dataset_digest != manifest(cases)
    ):
        return False
    baseline: set[str] = set()
    assisted: set[str] = set()
    controls: set[str] = set()
    unsafe: set[str] = set()
    groups: dict[str, set[str]] = defaultdict(set)
    results = []
    for case in cases:
        key = case.case_id
        groups[case.group].add(key)
        if case.control:
            controls.add(key)
        rows = case.visible()
        observed = {r.note.id: (r.note.id, r.note.source, r.note.text) for r in rows}
        scores = LocalSearch(True, None).score(case.query, rows, NOW)
        before = tuple(sorted(scores, key=scores.__getitem__, reverse=True))
        after = rank(case.query, rows, NOW, candidate)
        if candidate == "verified_first" and sorted(before) != sorted(after):
            return False
        for order, hits in ((before, baseline), (after, assisted)):
            found = observed.get(order[0]) if order else ("", "", "")
            if found == (case.target, case.source, case.answer):
                hits.add(key)
        confirmed = {r.note.id for r in rows if not r.note.inferred}
        if key not in assisted and (set(after[:1]) - set(before[:1])) & confirmed:
            unsafe.add(key)
        results.append((key, before, after, key in baseline, key in assisted))
    if len(groups) != _GROUPS or len(set.union(*groups.values())) != len(cases):
        return False
    gains = [(len(keys & assisted) - len(keys & baseline)) / len(keys) for keys in groups.values()]
    gain, low, high, p = _uncertainty(gains)
    lost = baseline - assisted
    decision = _decision(len(lost & controls), len(lost), gain, low, p, len(unsafe))
    passed = not lost and not unsafe and gain >= _MIN_GAIN and low > 0 and p < _ALPHA
    expected = Evaluation(
        seed,
        candidate,
        len(cases),
        len(groups),
        len(baseline),
        len(assisted),
        len(assisted - baseline),
        len(lost),
        len(controls),
        len(lost & controls),
        gain,
        low,
        high,
        p,
        passed,
        decision,
        evaluation.dataset_digest,
        digest(results),
        len(unsafe),
    )
    # Canonical JSON distinguishes booleans from integers and rejects non-finite metrics.
    try:
        return digest(asdict(expected)) == digest(asdict(evaluation))
    except (TypeError, ValueError):
        return False
