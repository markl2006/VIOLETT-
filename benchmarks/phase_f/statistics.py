"""Prespecified development contrasts using Phase E's scenario-cluster estimators."""

from collections import Counter, defaultdict
from math import ceil
from statistics import NormalDist, fmean

from ..phase_e.statistics import _estimate, _holm
from .accounting import consumption

AA_MARGIN = 0.05
AA_MIN = 30


def _contrast(candidates, *, test=True):
    # Remove a whole pair, never just the failing arm. Affected contrasts invalid.
    pairs = [(a, b) for a, b in candidates if a["success"] is not None and b["success"] is not None]
    result, clusters = _estimate(pairs, test=test)
    valid = bool(
        pairs
        and len(pairs) == len(candidates)
        and all(not r["missing"] for pair in pairs for r in pair)
    )
    wins = sum(a["success"] > b["success"] for a, b in pairs)
    losses = sum(a["success"] < b["success"] for a, b in pairs)
    result.update(
        wins=wins,
        losses=losses,
        ties=len(pairs) - wins - losses,
        valid=valid,
        excluded=len(candidates) - len(pairs),
    )
    if not valid or len(clusters) < 2:
        result.update(p=None, low=None, high=None)
    # Influence of an independent cluster on the task-weighted mean.
    n = len(clusters)
    needed = None
    if valid and n >= AA_MIN:
        var = sum((d - size * result["difference"]) ** 2 for d, size in clusters) / (n - 1)
        var *= (n / result["tasks"]) ** 2
        if var > 1e-12:
            z = NormalDist().inv_cdf
            needed = ceil(var * ((z(1 - 0.05 / 12) + z(0.8)) / 0.05) ** 2)
    result["target_clusters"] = needed
    return result


def _rate(rows):
    known = [r for r in rows if r["success"] is not None]
    token_rows = [r for r in known if consumption(r["calls"]) is not None]
    seconds = sum(r["elapsed_ns"] for r in known) / 1e9
    tokens = sum(consumption(r["calls"]) for r in token_rows)
    passed = sum(r["success"] for r in known)
    return {
        "planned": len(rows),
        "outcomes": len(known),
        "successes": passed,
        "failure_rate": 1 - passed / len(known) if known else None,
        "successes_per_second": passed / seconds if seconds else None,
        "successes_per_1k_tokens": (
            1000 * sum(r["success"] for r in token_rows) / tokens if tokens else None
        ),
        "measured": len(token_rows),
        "failures": dict(Counter(r["failure"] for r in rows if r["failure"])),
    }


def summarize(rows):
    indexed = defaultdict(dict)
    seen = {}
    for order, r in enumerate(rows):
        key = (r["task"], r["repeat"])
        identity = r["family"], r["cluster"], r["difficulty"]
        if key in indexed[r["arm"]] or seen.setdefault(key, identity) != identity:
            raise ValueError("inconsistent trial")
        indexed[r["arm"]][key] = (r, order)
    arms = sorted(indexed)

    def paired(a, b):
        left, right = indexed[a], indexed[b]
        return [
            (left[k][0], right[k][0])
            for k in sorted(left.keys() & right.keys())
            if left[k][0]["family"] != "robustness"
        ]

    contrasts = {arm: _contrast(paired("F", arm)) for arm in arms if arm not in {"F", "A2"}}
    _holm(contrasts)
    aa = _contrast(paired("A", "A2"))
    # Equivalence needs precision, variability and adequate independent scenarios.
    aa_ok = bool(
        aa["valid"] and aa["clusters"] >= AA_MIN and -AA_MARGIN < aa["low"] < aa["high"] < AA_MARGIN
    )
    by_arm = {}
    safety = {}
    for arm in arms:
        entries = [r for r, _ in indexed[arm].values()]
        robust = [r for r in entries if r["family"] == "robustness"]
        safety[arm] = (
            False
            if any(
                not r["integrity"] or r["success"] is False and r["family"] == "robustness"
                for r in entries
            )
            else True
            if robust and all(r["success"] is True for r in robust)
            else None
        )
        by_arm[arm] = _rate([r for r in entries if r["family"] != "robustness"])
    fd = paired("F", "D")
    comparable = bool(fd and contrasts["D"]["valid"])
    families = sorted({a["family"] for a, _ in fd})
    by_family = {
        "family_" + f: _contrast([(a, b) for a, b in fd if a["family"] == f], test=False)
        for f in families
    }
    order = {}
    for first in (True, False):
        deltas = [
            int(a["success"]) - int(b["success"])
            for a, b in fd
            if None not in (a["success"], b["success"])
            and (indexed["F"][a["task"], a["repeat"]][1] < indexed["D"][b["task"], b["repeat"]][1])
            == first
        ]
        order["full_first" if first else "full_last"] = {
            "pairs": len(deltas),
            "difference": fmean(deltas) if deltas else None,
        }
    matched = []
    for a, b in fd:
        x, y = consumption(a["calls"]), consumption(b["calls"])
        if x and y and 10 * abs(x - y) <= max(x, y):
            matched.append((a, b))
    return {
        "contrasts": contrasts,
        "aa": aa,
        "aa_ok": aa_ok,
        "aa_margin": AA_MARGIN,
        "aa_min_clusters": AA_MIN,
        "integrity": safety,
        "by_arm": by_arm,
        "by_family": by_family,
        "order": order,
        "matched": _contrast(matched, test=False),
        "comparable": comparable,
        "missing": sum(r["missing"] for r in rows),
        "unknown_outcomes": sum(r["success"] is None for r in rows),
    }
