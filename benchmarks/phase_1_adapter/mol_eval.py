"""Two paired Mixture-of-LoRA diagnostics over the same 40 held-out tasks."""

from collections.abc import Iterator
from dataclasses import asdict

from violett.prime.gate import Fixture, gate
from violett.prime.routing import ModelError

from . import evaluate as adapter
from .router import FAMILIES, route

ORACLE = "phase_1_adapter_mol_oracle"
ROUTER = "phase_1_adapter_mol_router"
SUITES = (ORACLE, ROUTER)
DIRECTORIES = [adapter.HELDOUT_EXT_FIXTURES_DIR, adapter.HELDOUT_FIXTURES_DIR]


def assignments(fixtures: list[Fixture]) -> Iterator[tuple[str, list[tuple[str, Fixture]]]]:
    """Group both suites together. Only the oracle uses ground truth for routing."""
    groups = {family: [] for family in (*FAMILIES, "base")}
    for fixture in fixtures:
        groups[fixture.family].append((ORACLE, fixture))
    for fixture in fixtures:
        prediction, _ = route(fixture.task)
        groups[prediction].append((ROUTER, fixture))
    for family, jobs in groups.items():
        if jobs:
            yield family, jobs


def metrics(pairs: list[dict], traces: list[dict], suite: str) -> dict:
    deltas = {}
    for family in FAMILIES:
        diffs = [r["candidate"] - r["baseline"] for r in pairs if r["family"] == family]
        deltas[family] = sum(diffs) / len(diffs)
    result = {"family_deltas": deltas}
    if suite == ROUTER:
        result["routing_accuracy"] = sum(t["routing_correct"] for t in traces) / len(traces)
    return result


def configuration(baseline: str) -> dict:
    return {"baseline_model": baseline, "candidate_model": "mixture", "fixtures_dir": DIRECTORIES}


async def evaluate(
    config: dict,
    *,
    arm_context: adapter.ArmContext,
    shared_baseline: tuple[list[Fixture], dict[str, str], list[dict]] | None = None,
    total: int | None = None,
) -> dict:
    """Use the Agent's cold, pinned, stop-on-exit contexts for each model.

    Run All has already measured these same prompts once on the baseline.
    A standalone pair of diagnostics first measures that batch itself.
    """
    baseline = config["baseline_model"]
    approvals = config["family_approvals"]
    tags = {entry["family"]: entry["tag"] for entry in approvals}
    if (
        len(approvals) != len(FAMILIES)
        or set(tags) != set(FAMILIES)
        or len(set(tags.values())) != len(FAMILIES)
        or baseline in tags.values()
    ):
        raise ModelError("model_identity_mismatch")
    tags["base"] = baseline
    if shared_baseline is None:
        from .full import load_sets

        groups = load_sets()
        fixtures = groups["heldout_ext"] + groups["heldout"]
        total = 3 * len(fixtures)
        outputs = {}
        measurements = []
        async with arm_context(adapter.benchmark_provider(baseline)) as (active, verify):
            adapter.check_provider(active, baseline)
            for fixture in fixtures:
                trace = {"id": fixture.id}
                output, score, latency = await adapter._call(
                    active, fixture, "baseline", total, trace=trace
                )
                await verify()
                outputs[fixture.id] = output
                trace.update(baseline_score=score, baseline_latency_ms=latency)
                measurements.append(trace)
    else:
        fixtures, outputs, measurements = shared_baseline
    if not total:
        raise ValueError("Missing full run task count")
    base = {row["id"]: row for row in measurements}
    candidates = {suite: {} for suite in SUITES}
    rows = {suite: {} for suite in SUITES}
    for predicted, jobs in assignments(fixtures):
        tag = tags[predicted]
        async with arm_context(adapter.benchmark_provider(tag)) as (active, verify):
            adapter.check_provider(active, tag)
            for suite, fixture in jobs:
                trace = {}
                if "baseline_error" in base[fixture.id]:
                    trace["baseline_error"] = base[fixture.id]["baseline_error"]
                answer, score, latency = await adapter._call(
                    active,
                    fixture,
                    "candidate",
                    total,
                    trace=trace,
                    mol_suite=suite,
                    routing_predicted=predicted,
                )
                await verify()
                candidates[suite][fixture.id] = answer
                rows[suite][fixture.id] = {
                    **trace,
                    "id": fixture.id,
                    "family": fixture.family,
                    "candidate_model": tag,
                    "routing_predicted": predicted,
                    "routing_correct": predicted == fixture.family,
                    "baseline_score": base[fixture.id]["baseline_score"],
                    "baseline_latency_ms": base[fixture.id]["baseline_latency_ms"],
                    "candidate_score": score,
                    "candidate_latency_ms": latency,
                }

    reports = {}
    for suite in SUITES:
        traces = [rows[suite][f.id] for f in fixtures]
        result = gate(
            fixtures, lambda f: outputs[f.id], lambda f, name=suite: candidates[name][f.id]
        )
        for row, pair in zip(traces, result.per_fixture, strict=True):
            if (row["baseline_score"], row["candidate_score"]) != (
                pair["baseline"],
                pair["candidate"],
            ):
                raise ModelError("invalid_adapter_report")
        reports[suite] = {
            "suite": suite,
            "complete": True,
            # Only reached after the injected context has verified every placement
            # and stopped every model. Lab enriches these pins with cold identities.
            "checks": {"model": {"tag": baseline}, "family_models": approvals},
            "execution_order": "batched",
            "config": configuration(baseline),
            "baseline_model": baseline,
            "candidate_model": "mixture",
            "traces": traces,
            "result": {**asdict(result), **metrics(result.per_fixture, traces, suite)},
        }
    return reports
