"""Reversible, opt-in Phase F policy over PRIME's existing executive and gateways."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from hashlib import sha256
from typing import Any

from .actions import ActionError
from .cognition import CognitiveController, Stage
from .context_priority import rank_notes
from .execution import CognitiveFeatures, choose_strategy, parse_object
from .planning import Plan, Route
from .routing import ModelError
from .types import BrainRequest, Budget, Mode
from .verification import Verification, validate_plan, validate_schema


@dataclass(frozen=True)
class PhaseFCognitivePolicy(CognitiveController):
    features: CognitiveFeatures = field(default_factory=CognitiveFeatures)
    contracts: Mapping[str, Any] = field(default_factory=dict)
    strategy: str | None = None

    @property
    def policy_id(self) -> str:
        # Resume under changed ablations/contracts must fail closed like other policy changes.
        flags = repr((self.features, dict(self.contracts), self.strategy))
        return "phase-f-v1-" + sha256(flags.encode()).hexdigest()[:12]

    def select(self, request: BrainRequest, route: Plan):
        text = request.text
        # The host executor wraps its current request separately from untrusted context.
        # Inspect no records, protocol vocabulary, or embedded settings when routing.
        try:
            envelope = parse_object(text)
            if isinstance(envelope, dict) and isinstance(envelope.get("request"), str):
                text = envelope["request"]
        except (ValueError, RecursionError):
            pass
        state = super().select(replace(request, text=text), route)
        state.policy = self.policy_id
        strategy = self.strategy or choose_strategy(
            text, self.contracts, adaptive=self.features.adaptive
        )
        if strategy not in {
            "direct",
            "contextual",
            "analytical",
            "planning",
            "tool-driven",
            "deliberative",
        }:
            raise ValueError("Invalid host strategy")
        state.decisions.append("strategy:" + strategy)
        if request.mode is Mode.AUTO and route.route is Route.ANSWER:
            if strategy == "direct":
                state.mode = Mode.INSTANT
            elif strategy in {"analytical", "planning", "deliberative"}:
                state.mode = Mode.DEEP
            else:
                state.mode = Mode.THOUGHTFUL
            state.selection = "phase_f_" + strategy
        if self.features.planning and self.contracts.get("kind") in {
            "schedule",
            "selection",
            "dependencies",
        }:
            state.stages = (
                Stage("constraints", "Check the public dependency, time and resource constraints."),
                *state.stages,
            )
        return state

    def limit(self, state, plan: Plan, budget: Budget) -> Budget:
        bounded = super().limit(state, plan, budget)
        if not self.features.recovery:
            bounded = replace(bounded, max_retries=0)
        # Adaptive routing allocates compute, never expands the host's budget.
        if self.features.adaptive and state.mode is Mode.INSTANT:
            bounded = replace(bounded, max_rounds=1, max_steps=1)
        return bounded

    def retrieve_memory(self) -> bool:
        return self.features.memory

    def rank_context(self, notes, request: BrainRequest):
        if not self.features.context:
            return notes
        return tuple(r.note for r in rank_notes(notes, request))

    def before_round(self, job, tools):
        if not self.features.metacognition or not job.cognition:
            return
        errors = [step.error for step in job.dialogue.steps if step.error]
        if len(errors) >= 2 and errors[-1] == errors[-2]:
            job.cognition.decisions.append("stop_no_progress")
            raise ModelError("no_progress")
        if (
            job.metrics.output_tokens >= job.budget.output_tokens
            or job.elapsed >= job.budget.seconds
        ):
            job.cognition.decisions.append("stop_compute")
            raise ModelError("budget_exhaustion")
        if errors:
            job.cognition.decisions.append("repairable_observation")

    def verify(self, job, answer: str) -> None:
        super().verify(job, answer)  # Existing safety/evidence contracts are never ablated.
        if not self.features.verification or not self.contracts:
            return
        try:
            output = parse_object(answer)
        except (ValueError, RecursionError):
            raise ActionError("invalid_structured_output") from None
        value = output.get("value", output) if isinstance(output, dict) else output
        checks: list[Verification] = []
        if "output_schema" in self.contracts:
            checks.append(validate_schema(value, self.contracts["output_schema"]))
        if self.features.planning and self.contracts.get("kind"):
            checks.append(validate_plan(value, self.contracts))
        verified = {step.call.name for step in job.dialogue.steps if step.result}
        if set(self.contracts.get("required_operations", ())) - verified:
            checks.append(Verification(False, ("unverified_completion",)))
        if job.cognition:
            job.cognition.decisions.append("objective_checks:" + str(len(checks)))
        for checked in checks:
            if not checked.valid:
                raise ActionError(checked.errors[0])

    def repair(self, job, code: str) -> bool:
        if not self.features.recovery:
            return False
        if code in {
            "schema_type",
            "schema_required",
            "schema_extra",
            "schema_range",
            "schema_enum",
            "invalid_structured_output",
            "dependency_violation",
            "resource_overlap",
            "resource_limit",
            "resource_blocked",
            "missing_jobs",
            "time_constraint",
            "invalid_duration",
            "invalid_job",
            "budget_limit",
            "incompatible_selection",
            "missing_required",
            "invalid_selection",
        }:
            state = job.cognition
            if (
                state
                and state.repairs < job.budget.max_retries
                and job.metrics.output_tokens < job.budget.output_tokens
                and job.elapsed < job.budget.seconds
                and not any(
                    s.call.name not in {"read_note", "search_notes", "calculate", "add"}
                    for s in job.dialogue.steps
                )
            ):
                state.note(code)
                state.repairs += 1
                return True
            return False
        return super().repair(job, code)


def production_controller(
    *,
    phase_f: bool = False,
    features: CognitiveFeatures | None = None,
    contracts: Mapping[str, Any] | None = None,
) -> CognitiveController:
    """Explicit host selection. Existing production behavior remains the default."""
    if type(phase_f) is not bool:
        raise ValueError("Expected boolean Phase F opt-in")
    return (
        PhaseFCognitivePolicy(features=features or CognitiveFeatures(), contracts=contracts or {})
        if phase_f
        else CognitiveController()
    )
