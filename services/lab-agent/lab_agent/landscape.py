"""Validate the reviewed smoke method and its observations before marking a run complete."""

import json
from datetime import UTC, datetime

from benchmarks.landscape import BUDGET, MAX_CALLS, TURN_ERRORS, protocol, schedule
from violett.prime.routing import ModelError

from .contracts import Fault, Row, Settings, require
from .qualification import validate_environment

_FIELDS = {
    "scope",
    "platform",
    "utc",
    "complete",
    "suite",
    "seed",
    "repeats",
    "manifest",
    "checks",
    "rows",
}
_ROW = {
    "task",
    "category",
    "repeat",
    "arm",
    "before",
    "after",
    "status",
    "error",
    "scores",
    "elapsed_ns",
    "first_token_ns",
    "first_visible_ns",
    "calls",
}
_COUNTERS = {"input_tokens", "output_tokens", "duration_ns", "eval_ns", "load_ns", "prompt_eval_ns"}


def _count(x: object, limit: int = 2**53 - 1) -> bool:
    return type(x) is int and 0 <= x <= limit


def _measurements(row: Row, succeeded: bool) -> None:
    elapsed = row["elapsed_ns"]
    first, visible = row["first_token_ns"], row["first_visible_ns"]
    calls = row["calls"]
    require(
        _count(elapsed)
        and (first is None or _count(first, elapsed))
        and (
            visible is None or (_count(visible, elapsed) and first is not None and first <= visible)
        )
        and type(calls) is list
        and len(calls) <= (1 if row["arm"] == "bare" else MAX_CALLS)
        and (not succeeded or (calls and first is not None and visible is not None)),
        "invalid_observation",
    )
    remaining = BUDGET.output_tokens
    for i, call in enumerate(calls):
        require(
            call.keys() == _COUNTERS | {"completed"}
            and type(call["completed"]) is bool
            and all(call[k] is None or _count(call[k]) for k in _COUNTERS)
            and (call["input_tokens"] or 0) <= BUDGET.context_tokens
            and (call["output_tokens"] or 0) <= remaining,
            "invalid_usage",
        )
        if not call["completed"]:
            require(
                not succeeded and all(call[k] is None for k in _COUNTERS),
                "invalid_usage",
            )
        remaining -= call["output_tokens"] or 0
        if i + 1 < len(calls):
            require(call["output_tokens"] is not None and remaining > 0, "invalid_usage")


def completed_outcomes(report: Row, settings: Settings, commit: str) -> Row:
    """Require every paired observation, including errors. Never regrade hidden text."""
    try:
        require(
            report.keys() == _FIELDS
            and report["complete"] is True
            and datetime.fromisoformat(report["utc"]).tzinfo == UTC
            and report["suite"] == settings.suite
            and type(report["seed"]) is int
            and report["seed"] == settings.seed
            and type(report["repeats"]) is int
            and report["repeats"] == settings.repeats
            and type(report["rows"]) is list
            and len(report["rows"]) == settings.repeats * 8,
            "invalid_schedule",
        )
        # JSON equality keeps true/false distinct from 1/0 in untrusted input.
        expected = protocol(settings.suite, commit)
        require(
            json.dumps(report["manifest"], sort_keys=True) == json.dumps(expected, sort_keys=True),
            "invalid_manifest",
        )
        validate_environment(report, settings)
        trials = schedule(settings.suite, settings.repeats)
        failures = misses = 0
        for (repeat, case, arm), row in zip(trials, report["rows"], strict=True):
            require(
                row.keys() == _ROW
                and type(row["repeat"]) is int
                and row["repeat"] == repeat
                and row["arm"] == arm
                and row["task"] == case.task
                and row["category"] == case.category,
                "invalid_schedule",
            )
            succeeded = row["status"] == "succeeded"
            require(
                row["status"] in ("succeeded", "failed", "blocked", "cancelled")
                and (row["error"] is None or (not succeeded and row["error"] in TURN_ERRORS)),
                "invalid_observation",
            )
            _measurements(row, succeeded)
            grades = row["scores"]
            require(grades.keys() == {"strict", "loose", "correct"}, "invalid_scores")
            if not succeeded:
                require(all(g is None for g in grades.values()), "invalid_scores")
                failures += 1
            elif settings.suite == "ifeval":
                require(
                    type(grades["strict"]) is bool
                    and type(grades["loose"]) is bool
                    and grades["correct"] is None
                    and (grades["loose"] or not grades["strict"]),
                    "invalid_scores",
                )
                misses += int(not grades["strict"])
            else:
                require(
                    type(grades["correct"]) is bool
                    and grades["strict"] is None
                    and grades["loose"] is None,
                    "invalid_scores",
                )
                misses += int(not grades["correct"])
        count = len(report["rows"])
        return {
            "scheduled": count,
            "captured": count,
            "runtime_successes": count - failures,
            "runtime_failures": failures,
            "evaluation_misses": misses,
        }
    except ModelError as exc:
        raise Fault(exc.code) from None
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise Fault("invalid_landscape") from None
