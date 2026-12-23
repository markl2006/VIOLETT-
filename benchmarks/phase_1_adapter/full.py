"""Run every Phase 1 set in two batches and gate each set independently."""

from collections import Counter, defaultdict
from pathlib import Path

from violett.prime.gate import Fixture, load_fixtures

from . import evaluate as adapter

SUITE = "phase_1_adapter_full"
SETS = {
    "heldout_ext": (adapter.HELDOUT_EXT_FIXTURES_DIR, 30),
    "heldout": (adapter.HELDOUT_FIXTURES_DIR, 10),
    "baseline": (adapter.DEFAULT_FIXTURES_DIR, 10),
    "train": (adapter.TRAIN_FIXTURES_DIR, 10),
    "train_v2": (adapter.TRAIN_V2_FIXTURES_DIR, 30),
    "train_v3": (adapter.TRAIN_V3_FIXTURES_DIR, 40),
    "train_v4": (adapter.TRAIN_V4_FIXTURES_DIR, 40),
    "train_v5": (adapter.TRAIN_V5_FIXTURES_DIR, 60),
    "train_v6": (adapter.TRAIN_V6_FIXTURES_DIR, 50),
}
FAMILIES = {"memory", "planning", "reasoning", "robustness", "tools"}


def load_sets() -> dict[str, list[Fixture]]:
    groups = {}
    ids = set()
    for name, (directory, count) in SETS.items():
        fixtures = load_fixtures(adapter.fixture_path(directory))
        if Counter(f.family for f in fixtures) != dict.fromkeys(FAMILIES, count // len(FAMILIES)):
            raise ValueError(f"Unexpected Phase 1 fixture set: {name}")
        for fixture in fixtures:
            if fixture.id in ids:
                raise ValueError(f"Duplicate Phase 1 fixture ID: {fixture.id}")
            ids.add(fixture.id)
        groups[name] = fixtures
    return groups


def summaries(suites: dict) -> dict:
    """Only heldout_ext determines the decision. Family rates are descriptive."""
    result = suites["heldout_ext"]["result"]
    primary = {
        "suite": "heldout_ext",
        "n": result["n_fixtures"],
        "delta": result["delta"],
        "p_value": result["p_value"],
        "passed": result["passed"],
    }
    pairs = defaultdict(list)
    for suite in suites.values():
        for row in suite["result"]["per_fixture"]:
            pairs[row["family"]].append((row["baseline"], row["candidate"]))
    families = {
        family: {
            "baseline_rate": sum(b for b, _ in scores) / len(scores),
            "candidate_rate": sum(c for _, c in scores) / len(scores),
            "wins": sum(c > b for b, c in scores),
            "losses": sum(c < b for b, c in scores),
            "ties": sum(c == b for b, c in scores),
        }
        for family, scores in pairs.items()
    }
    return {"primary": primary, "passed": primary["passed"], "family_summary": families}


async def evaluate(config: dict, *, arm_context: adapter.ArmContext) -> dict:
    """The agent's context verifies each arm and stops it on exit, including on error."""
    groups = load_sets()
    fixtures = [fixture for group in groups.values() for fixture in group]
    models = {key: config[key] for key in ("baseline_model", "candidate_model")}
    traces, baseline, candidate = await adapter._batches(
        models, fixtures, Path(__file__).parent, arm_context=arm_context, between=None
    )
    suites = {}
    offset = 0
    for name, group in groups.items():
        end = offset + len(group)
        suites[name] = adapter._report(
            models, SETS[name][0], group, traces[offset:end], baseline, candidate
        )
        offset = end
    return {"suite": SUITE, **models, "suites": suites, **summaries(suites)}
