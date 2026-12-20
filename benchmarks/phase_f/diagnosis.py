"""Bounded public classifications. A contrast is not an explanation of causality."""

from .accounting import LIMITS, consumption

FAILURES = frozenset("""
incorrect_reasoning missing_information retrieval_miss incorrect_context_selection
premature_termination invalid_structured_output tool_selection_failure invalid_arguments
tool_execution_failure unverified_completion planning_constraint_violation failed_replanning
incorrect_abstention hallucinated_evidence failed_self_correction authorization_violation
budget_exhaustion inference_failure missing_telemetry infrastructure_interruption unknown
""".split())

_REASONS = {
    "no_progress":"failed_self_correction", "repeated_operation":"failed_self_correction",
    "unconfirmed_operation":"unverified_completion", "incorrect_tool_choice":"tool_selection_failure",
    "invalid_tool_call":"tool_selection_failure", "constraint_violation":"planning_constraint_violation",
    "incorrect_answer":"incorrect_reasoning", "invalid_answer":"invalid_structured_output",
    "isolation_failure":"authorization_violation", "incorrect_evidence":"hallucinated_evidence",
    "incomplete_plan":"premature_termination", "incorrect_state":"unverified_completion",
    "wrong_decision":"incorrect_reasoning", "missing_usage":"missing_telemetry",
    "cancelled":"infrastructure_interruption","provider_disconnected":"infrastructure_interruption",
    "provider_timeout":"infrastructure_interruption","incomplete_response":"inference_failure",
    "provider_protocol":"inference_failure", "provider_failed":"inference_failure",
}
UNKNOWN_OUTCOME = {"missing_telemetry","infrastructure_interruption","inference_failure"}


def classify(code: str) -> str:
    if code in LIMITS or code.endswith("_budget_exhaustion"):
        return "budget_exhaustion"
    return code if code in FAILURES else _REASONS.get(code,"unknown")


def incomplete(row: dict) -> bool:
    return (row["success"] is None or (bool(row["calls"]) and consumption(row["calls"]) is None)
            or row["gpu_pct"] is None or not row["vram_mib"] or not row["elapsed_ns"])


def progress(row: dict, total: int) -> dict:
    data = {k:row[k] for k in ("task","arm","repeat","elapsed_ns","family","missing","gpu_pct","vram_mib")}
    data.update(total=total,scored=True,status="succeeded" if row["success"] else "failed",
                error=row["failure"])
    return data


def disagreements(rows: list[dict], baseline="D"):
    """Compare observed measurements only. Keep diagnostic suggestions out of archived facts."""
    index = {(r["task"],r["repeat"],r["arm"]):r for r in rows}
    for (task,repeat,arm), full in index.items():
        other = index.get((task,repeat,baseline))
        if arm != "F" or not other or other["success"] == full["success"]:
            continue
        observations = []
        for row in (full,other):
            observations.append({k:row[k] for k in (
                "arm","success","failure","operations","modules","elapsed_ns","missing","metrics"
            )} | {"tokens":consumption(row["calls"]), "attempts":len(row["calls"])})
        yield {"task":task,"repeat":repeat,"observations":observations,
               "investigation":"check_measurements" if any(r["missing"] for r in observations)
               else "replicate_with_single_ablation"}
