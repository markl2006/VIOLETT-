"""Opt-in allocation of reasoning effort from host evidence and remaining resources."""

import json
import re
from dataclasses import dataclass, field
from typing import ClassVar

from .cognition import CognitiveController, CognitiveState
from .planning import Plan, Route
from .routing import ModelError
from .types import BrainRequest, Budget, Mode
from .work import Job

_STAKES = re.compile(
    r"\b(delete|erase|deploy|publish|share|send|transfer|pay|purchase|irreversible)\b",
    re.IGNORECASE,
)
_UNCERTAIN = re.compile(
    r"\b(uncertain|unsure|unknown|conflicting|contradict\w*|disagree\w*|unverified|missing)\b",
    re.IGNORECASE,
)
_CALCULATION = {"calculate", "option_a", "option_b"}


def _room(budget: Budget, used: int = 0, elapsed: float = 0, spent: int = 0) -> bool:
    # Allocation thresholds only. The executive and router still own hard ceilings.
    return (
        budget.output_tokens - used >= 128
        and budget.seconds - elapsed >= 0.5
        and (spent == 0 or spent < budget.max_cost_micros)
    )


def _has_evidence(job: Job) -> bool:
    for block in job.dialogue.background:
        if (
            block.source
            and not block.source.startswith("procedure:")
            and json.loads(block.record).get("status") == "confirmed"
        ):
            return True
    for step in job.dialogue.steps:
        if step.result and step.call.name in {"search_notes", "read_note"}:
            observation = json.loads(step.result)
            if any(n.get("status") == "confirmed" for n in observation.get("notes", [observation])):
                return True
    return False


@dataclass(frozen=True)
class MetacognitivePolicy(CognitiveController):
    """A strategy selector only. Grants, verification and execution stay with PRIME."""

    adaptive: bool = field(default=True, init=False)
    policy_id: ClassVar[str] = "metacognition-v1"

    def select(self, request: BrainRequest, route: Plan) -> CognitiveState:
        state = super().select(request, route)
        state.policy = self.policy_id
        steps = {s.key for s in state.stages}
        consequential = route.route != Route.ANSWER or bool(_STAKES.search(request.text))
        uncertain = bool(_UNCERTAIN.search(request.text))
        state.decisions.extend(
            (
                "reversibility_unknown" if consequential else "answer_only",
                "uncertainty_signal" if uncertain else "no_uncertainty_signal",
                "dependent_checks" if len(steps) > 2 else "single_check",
            )
        )
        if request.mode != Mode.AUTO or route.route != Route.ANSWER or state.mode == Mode.INSTANT:
            state.decisions.append(state.selection if route.route == Route.ANSWER else "host_route")
            return state
        # Depth can add value when independent checks can actually resolve the question.
        justified = len(steps) > 2 or (len(steps) > 1 and (uncertain or consequential))
        state.mode = Mode.DEEP if justified else Mode.THOUGHTFUL
        state.selection = "independent_checks" if justified else "defer_extra_compute"
        state.decisions.append(state.selection)
        return state

    def limit(self, state: CognitiveState, plan: Plan, budget: Budget) -> Budget:
        if (
            plan.route == Route.ANSWER
            and state.selection != "override"
            and (not _room(budget) or budget.max_steps < len(state.stages) - 1)
        ):
            state.decisions.append("limited_compute")
            if state.mode == Mode.DEEP:
                state.mode = Mode.THOUGHTFUL
        return super().limit(state, plan, budget)

    def before_round(self, job: Job, tools: tuple[str, ...]) -> None:
        state = job.cognition
        if not state or job.plan.route != Route.ANSWER:
            return
        requirements = {s.key for s in state.stages}
        gap = "sources" in requirements and not _has_evidence(job)
        if "sources" in requirements:
            state.decisions.append("evidence_gap" if gap else "source_observed")
        unavailable = bool(requirements & _CALCULATION and "calculate" not in tools)
        if unavailable:
            state.decisions.append("calculator_unavailable")
        if job.request.mode != Mode.AUTO:
            return
        if unavailable or (gap and not {"read_note", "search_notes"}.intersection(tools)):
            if state.mode == Mode.DEEP:
                state.mode = Mode.THOUGHTFUL
            state.decisions.append("no_verification_path")
        steps = job.dialogue.steps
        if steps and steps[-1].error:
            failures = sum(bool(step.error) for step in steps) + state.repairs
            stalled = len(steps) >= 2 and steps[-1].error == steps[-2].error
            if stalled or failures > job.budget.max_retries:
                state.decisions.append("stop_no_progress")
                raise ModelError("no_progress")
            state.decisions.append("alternative_available")

    @staticmethod
    def repair(job: Job, code: str) -> bool:
        """Escalate only on independent rejection, with a useful, bounded next step."""
        state = job.cognition
        if not state or job.request.mode != Mode.AUTO:
            return CognitiveController.repair(job, code)
        state.note(code)
        if not _room(job.budget, job.metrics.output_tokens, job.elapsed, job.reserved_micros):
            state.decisions.append("stop_compute")
            return False
        if (
            state.mode == Mode.INSTANT
            or state.repairs
            or "reversibility_unknown" in state.decisions
            or "no_verification_path" in state.decisions
            or (
                code.startswith("missing_")
                and (
                    len(job.dialogue.steps) >= job.budget.max_steps
                    or job.metrics.tool_rounds >= job.budget.max_rounds
                )
            )
        ):
            state.decisions.append("stop_low_benefit")
            return False
        previous = state.mode
        state.mode = Mode.DEEP
        if not CognitiveController.repair(job, code):
            state.mode = previous
            state.decisions.append("stop_not_repairable")
            return False
        state.decisions.append("repair_with_verifier")
        return True
