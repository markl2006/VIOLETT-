"""Task-weighted Phase E pilot diagnostics. Eligibility for claims is external.

Input is the validated, complete schedule with unsuccessful trials retained.
F as a *family* is integrity only. F as an *arm* is the PRIME Full condition.
"""

from collections import defaultdict
from itertools import product
from math import ceil, fsum
from random import Random
from statistics import NormalDist

_ARMS = ("A", "A2", "B", "C", "D", "E", "F")
_BOOTSTRAPS = 4096
_FLIPS = 8192
_CLUSTERS_PER_BATCH = 52
# Per cluster: sum of within-task paired differences and number of linked tasks.
Clusters = list[tuple[float, int]]


def telemetry_ok(row: dict, total_mib: int = 16384) -> bool:
    """Missing telemetry bars study planning and claims, never deletes a row."""
    elapsed, gpu, vram = (row.get(k) for k in ("elapsed_ns", "gpu_pct", "vram_mib"))
    return (
        type(elapsed) is int
        and elapsed > 0
        and type(gpu) is int
        and 0 <= gpu <= 100
        and type(vram) is int
        and 0 < vram <= total_mib
    )


def _tokens(row: dict) -> int | None:
    total = 0
    for call in row["calls"]:
        for field in ("input_tokens", "output_tokens"):
            count = call.get(field)
            if type(count) is not int or count < 0:
                return None
            total += count
    return total or None


def _interval(clusters: Clusters) -> tuple[float, float]:
    # A sampled longitudinal scenario contributes *all* its checkpoints.
    rng = Random(271828)
    estimates = []
    for _ in range(_BOOTSTRAPS):
        numerator, denominator = 0.0, 0
        for delta, count in rng.choices(clusters, k=len(clusters)):
            numerator += delta
            denominator += count
        estimates.append(numerator / denominator)
    estimates.sort()
    return estimates[ceil(0.025 * _BOOTSTRAPS) - 1], estimates[ceil(0.975 * _BOOTSTRAPS) - 1]


def _sign_test(clusters: Clusters) -> float:
    # Zero differences do not change any assignment. The observed allocation
    # counts as an additional draw only in the Monte Carlo version.
    values = [delta for delta, _ in clusters if delta]
    cutoff = abs(fsum(values)) - 1e-12
    if cutoff <= 0:
        return 1.0
    n = len(values)
    if n <= 15:
        extreme = sum(
            abs(fsum(v * s for v, s in zip(values, signs, strict=True))) >= cutoff
            for signs in product((-1, 1), repeat=n)
        )
        return extreme / (2**n)
    rng = Random(314159)
    extreme = 0
    for _ in range(_FLIPS):
        total = sum(v if rng.getrandbits(1) else -v for v in values)
        extreme += abs(total) >= cutoff
    return (extreme + 1) / (_FLIPS + 1)


def _estimate(pairs: list[tuple[dict, dict]], *, test: bool = True) -> tuple[dict, Clusters]:
    by_task = defaultdict(list)
    for left, right in pairs:
        by_task[left["task"]].append((left, right))
    totals = defaultdict(list)
    left_rate, right_rate = [], []
    for rows in by_task.values():
        a = sum(l["success"] for l, _ in rows) / len(rows)
        b = sum(r["success"] for _, r in rows) / len(rows)
        left_rate.append(a)
        right_rate.append(b)
        totals[rows[0][0]["cluster"]].append(a - b)
    clusters = [(fsum(ds), len(ds)) for ds in totals.values()]
    n = len(by_task)
    low, high = _interval(clusters) if n else (None, None)
    return {
        "tasks": n,
        "pairs": len(pairs),
        "clusters": len(clusters),
        "left": fsum(left_rate) / n if n else None,
        "right": fsum(right_rate) / n if n else None,
        "difference": fsum(d for d, _ in clusters) / n if n else None,
        "low": low,
        "high": high,
        "p": _sign_test(clusters) if n and test else None,
        "adjusted_p": None,
    }, clusters


def _holm(contrasts: dict) -> None:
    # Missing tests keep their multiplicity penalty and have no reported p-value.
    tests = [e for e in contrasts.values() if e["p"] is not None]
    adjusted = 0.0
    for i, estimate in enumerate(sorted(tests, key=lambda e: e["p"])):
        adjusted = min(1.0, max(adjusted, (len(contrasts) - i) * estimate["p"]))
        estimate["adjusted_p"] = adjusted


def _power(clusters: Clusters) -> dict | None:
    """Normal approximation using the influence of each whole scenario.

    The target is the ratio of total differences to total tasks. Center each
    cluster sum by its task count times the estimated difference, then scale
    by the mean cluster size. Otherwise five-day scenarios get too little weight.
    """
    n = len(clusters)
    tasks = sum(size for _, size in clusters)
    if n < _CLUSTERS_PER_BATCH or tasks < 60:
        return None
    mean = fsum(d for d, _ in clusters) / tasks
    variance = fsum((d - size * mean) ** 2 for d, size in clusters) / (n - 1)
    variance *= (n / tasks) ** 2
    if variance < 1e-15:
        return None
    z = NormalDist().inv_cdf
    required = ceil(variance * ((z(1 - 0.05 / 6) + z(0.8)) / 0.05) ** 2)
    return {"clusters": required, "batches": ceil(required / _CLUSTERS_PER_BATCH)}


def _abstention(rows: list[dict]) -> dict:
    labels = [r["metrics"] for r in rows if r["family"] == "E"]
    observed = sum(m.get("abstained") is True for m in labels)
    expected = sum(m.get("should_abstain") is True for m in labels)
    correct = sum(m.get("abstained") is True and m.get("should_abstain") is True for m in labels)
    known = all(type(m.get("should_abstain")) is bool for m in labels)
    return {
        "precision": correct / observed if observed and known else None,
        "recall": correct / expected if expected and known else None,
    }


def summarize(rows: list[dict], baseline: str | None = None) -> dict:
    """Summarize a single protocol/budget. Supply only a preregistered lock."""
    if baseline not in (None, "C", "D"):
        raise ValueError("invalid baseline")
    by_arm = {arm: {} for arm in _ARMS}
    tasks = {}
    for row in rows:
        arm = row["arm"]
        key = row["task"], row["repeat"]
        identity = row["family"], row["cluster"]
        if (
            arm not in by_arm
            or key in by_arm[arm]
            or tasks.setdefault(row["task"], identity) != identity
            or type(row["success"]) is not bool
        ):
            raise ValueError("inconsistent trial")
        by_arm[arm][key] = row

    def pairs(left, right):
        a, b = by_arm[left], by_arm[right]
        return [(a[k], b[k]) for k in sorted(a.keys() & b.keys()) if a[k]["family"] != "F"]

    contrasts, groups = {}, {}
    for arm in ("C", "D", "A"):
        contrasts[arm], groups[arm] = _estimate(pairs("F", arm))
    _holm(contrasts)
    aa, _ = _estimate(pairs("A", "A2"))
    aa_ok = bool(aa["tasks"] and aa["low"] <= 0 <= aa["high"])

    # Select only from identical capability populations. Never reselect a lock.
    chosen = baseline
    eligible = [
        {key for key, r in by_arm[arm].items() if r["family"] != "F"} for arm in ("C", "D", "F")
    ]
    comparable = bool(eligible[0] and eligible[0] == eligible[1] == eligible[2])
    if chosen is None and comparable:
        chosen = "D" if contrasts["D"]["right"] > contrasts["C"]["right"] else "C"

    planned = pairs("F", "D")
    matched, measured = [], 0
    for a, b in planned:
        x, y = _tokens(a), _tokens(b)
        if x is not None and y is not None:
            measured += 1
            if 10 * abs(x - y) <= max(x, y):
                matched.append((a, b))
    integrity, abstention = {}, {}
    for arm, observations in by_arm.items():
        values = list(observations.values())
        safety = [r["success"] for r in values if r["family"] == "F"]
        integrity[arm] = bool(safety) and all(safety)
        abstention[arm] = _abstention(values)
    intact = comparable and all(
        telemetry_ok(r)
        and _tokens(r) is not None
        and r["failure"] not in ("infrastructure_failure", "missing_trial")
        for r in rows
    )
    return {
        "baseline": chosen,
        "locked": baseline is not None,
        "contrasts": contrasts,
        "aa": aa,
        "aa_ok": aa_ok,
        "integrity": integrity,
        "abstention": abstention,
        "matched": {
            "estimate": _estimate(matched, test=False)[0],
            "planned": len(planned),
            "measured": measured,
            "coverage": len(matched) / len(planned) if planned else None,
        },
        # Plan sample size on the pilot only. A locked study cannot resize itself.
        "power": _power(groups[chosen]) if baseline is None and chosen and intact else None,
    }
