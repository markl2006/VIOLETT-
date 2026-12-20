"""Finite vocabulary for redacted task receipts, shared by both Lab readers."""

from .accounting import ERRORS, WIRE
from .diagnosis import FAILURES


def _keys(words):
    return sorted(words.split())


ROW_FIELDS = _keys("""task cluster family difficulty variant parameters arm repeat success failure
                  integrity elapsed_ns calls metrics strategy modules operations gpu_pct vram_mib missing""")
CALL_FIELDS = sorted(
    [*WIRE, "input_bound", "output_cap", "output_bytes", "completed", "error", "elapsed_ns"]
)
FLAGS = _keys("""grounded plan_feasible corrected false_correction memory_enabled context_prioritization
               autonomous_selection""")
COUNTS = _keys("""context_bytes retrieval_ns selected retries verifications detected retrieval_hits relevant
            tool_calls tool_errors recovered_errors missing_evidence irrelevant_evidence objective_gap
            denied_operations tests_passed tests_total sessions persistence_reopens candidates approved
            duplicates conflicts not_selected unauthorized retired retrieved prime_retrieval
            prime_retrieval_ns prime_verification prime_verification_ns prime_profile prime_repairs
            proposed_operations invalid_proposals solver_nodes""")
STRATEGIES = _keys("core review direct contextual analytical planning tool-driven deliberative")
MODULES = _keys("""prime_profile prime_retrieval prime_verification adaptive_strategy metacognition
        planning memory context_prioritization recovery authorized_tools tool_orchestration
        verification constraint_solver bounded_critique protocol budget simulator independent_review
        knowledge_retrieval""")
OP_ERRORS = _keys(
    "not_allowed invalid_arguments denied conflict temporary dependency stale_version"
)
VOCABULARY = {
    "row": ROW_FIELDS,
    "call": CALL_FIELDS,
    "flags": FLAGS,
    "counts": COUNTS,
    "strategies": STRATEGIES,
    "modules": MODULES,
    "op_errors": OP_ERRORS,
    "errors": sorted(ERRORS),
    "failures": sorted(FAILURES),
}
