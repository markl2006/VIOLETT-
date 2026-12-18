"""Optional metadata for the synthetic tool probe. Never emit model text or arguments."""

import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from violett.prime.actions import ActionError
from violett.prime.builtins import _verify_calculation
from violett.prime.evidence import (
    _DECLINE,
    _GROWTH,
    _RATE,
    _check_direction,
    _check_percentage,
    _matches,
)
from violett.prime.routing import Inference, ModelError
from violett.prime.types import Budget, Finish, ToolCall
from violett.prime.work import Job

from .local_models import Meter

_TOOLS = frozenset({"add", "search_notes", "read_note", "calculate", "project_state"})
_OPERATIONS = frozenset({"add", "subtract", "multiply", "divide", "percent_change"})
_CATEGORIES = {
    **dict.fromkeys(
        (
            "invalid_tool_call",
            "provider_protocol",
            "provider_failed",
            "incomplete_response",
            "provider_timeout",
            "provider_disconnected",
            "unsupported_model",
            "remote_model",
            "hidden_content",
            "missing_usage",
        ),
        "parser_or_model",
    ),
    **dict.fromkeys(("invalid_arguments", "not_allowed", "unexpected_call"), "tool_validation"),
    **dict.fromkeys(
        ("tool_failed", "tool_timeout", "division_by_zero", "note_unavailable"), "tool_execution"
    ),
    "verification_failed": "tool_result_verification",
    **dict.fromkeys(
        (
            "unverified_calculation",
            "missing_calculation",
            "ungrounded_inputs",
            "unexpected_answer",
            "unverified_action",
        ),
        "answer_verification",
    ),
    **dict.fromkeys(
        (
            "unverified_tool_workflow",
            "missing_memory_source",
            "wrong_provider_or_profile",
            "no_visible_answer",
        ),
        "workflow_verification",
    ),
    **dict.fromkeys(
        (
            "output_limit",
            "context_limit",
            "step_limit",
            "round_limit",
            "generation_limit",
            "deadline_exceeded",
            "retry_limit",
            "repeated_call",
        ),
        "budget_or_policy",
    ),
}
_INVOKED = frozenset(
    {"tool_failed", "tool_timeout", "division_by_zero", "note_unavailable", "verification_failed"}
)


def _name(name: str) -> str:
    return name if name in _TOOLS else "unregistered"


def _code(code: str) -> str | None:
    return code if code in _CATEGORIES else "unrecognized" if code else None


@dataclass(frozen=True)
class Change:
    earlier: int
    current: int
    percent: int
    source: str


THROUGHPUT = Change(80, 100, 25, "Prime/Projects/multistep.md")


@dataclass
class ToolDiagnostics(Meter):
    change: Change | None = THROUGHPUT
    proposals: list[dict[str, Any]] = field(default_factory=list)
    candidate_checks: list[dict[str, Any]] = field(default_factory=list)
    model_errors: list[dict[str, Any]] = field(default_factory=list)

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        model_round = len(self.inputs) + 1
        text = ""
        has_calls = False
        try:
            async with aclosing(super().stream(prompt, budget)) as parts:
                async for part in parts:
                    if isinstance(part, ToolCall):
                        has_calls = True
                        self.proposals.append(
                            {
                                "model_round": model_round,
                                "name": _name(part.name),
                                "parser_validation": True,
                            }
                        )
                    elif self.change and isinstance(part, str):
                        text += part
                    yield part
            if text and not has_calls and self.change:
                expected = Decimal(self.change.percent)
                direction, opposite = (_GROWTH, _DECLINE) if expected > 0 else (_DECLINE, _GROWTH)
                try:
                    _check_percentage(text, expected)
                    matches = True
                except ActionError:
                    matches = False
                try:
                    _check_direction(text, expected)
                    direction_valid = True
                except ActionError:
                    direction_valid = False
                decline = _DECLINE.search(text)
                rates = _RATE.findall(text)
                self.candidate_checks.append(
                    {
                        "model_round": model_round,
                        "percent_claim_matches_expected": matches,
                        "percentage_present": bool(rates),
                        "percentage_values_match_expected": bool(rates)
                        and all(
                            _matches(
                                -abs(Decimal(v)) if expected < 0 and decline else Decimal(v),
                                expected,
                            )
                            for v in rates
                        ),
                        "direction_valid": direction_valid,
                        "expected_direction_present": bool(direction.search(text))
                        and not bool(opposite.search(text)),
                    }
                )
        except ModelError as exc:
            self.model_errors.append({"model_round": model_round, "code": _code(exc.code)})
            raise

    def finish(self, job: Job | None, code: str = "") -> dict[str, Any]:
        rows = []
        for step in job.dialogue.steps if job else ():
            result, error = bool(step.result), step.error
            row: dict[str, Any] = {
                "name": _name(step.call.name),
                "tool_round": step.round,
                "schema_validation": False
                if error == "invalid_arguments"
                else True
                if result or error in _INVOKED
                else None,
                "execution": True
                if result or error == "verification_failed"
                else False
                if error in _INVOKED
                else None,
                "result_verification": True
                if result
                else False
                if error == "verification_failed"
                else None,
                "error": _code(error),
            }
            if self.change and step.call.name == "calculate":
                args = step.call.arguments
                operation = args.get("operation")
                row["operation"] = operation if operation in _OPERATIONS else "unrecognized"
                row["expected_operands_match"] = (
                    type(args.get("left")) is int
                    and args["left"] == self.change.earlier
                    and type(args.get("right")) is int
                    and args["right"] == self.change.current
                )
                # Only release results from independently checked calculations on
                # public fixture values. Unknown arguments/results stay private.
                if (
                    result
                    and not error
                    and args.keys() == {"operation", "left", "right"}
                    and operation in _OPERATIONS
                    and all(
                        type(args[k]) is int
                        and args[k] in (self.change.earlier, self.change.current)
                        for k in ("left", "right")
                    )
                ):
                    try:
                        if _verify_calculation(args, step.result):
                            row["verified_result"] = json.loads(step.result)["result"]
                    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
                        pass
            rows.append(row)
        return {
            "proposals": self.proposals,
            "candidate_checks": self.candidate_checks,
            "model_errors": self.model_errors,
            "steps": rows,
            "fixture_source_present": bool(job and self.change.source in job.sources)
            if self.change
            else None,
            "failure_code": _code(code),
            "failure_category": _CATEGORIES.get(code, "unrecognized") if code else None,
        }
