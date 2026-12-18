"""Opt-in Lab observations for the synthetic suites only.

The agent owns durable sequence numbers, UTC timestamps and the protocol version.
No raw provider frames, hidden output, job objects or exception messages cross
this boundary. CLI runs without capture retain their existing report contract.
"""

import asyncio
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from violett.prime.brain import StageSample
from violett.prime.routing import Inference, ModelError
from violett.prime.types import BrainResponse, Budget, Finish, Status, ToolCall

Row = dict[str, Any]
Sink = Callable[[str, Row], None]
_sink = ContextVar[Sink | None]("lab_observer", default=None)
_lane = ContextVar("lab_lane", default="foreground")
_reported = ContextVar("lab_failure", default=False)
# An explicitly authorized answer comes only from the validated visible channel
# on synthetic fixtures. Never serialize arbitrary user conversations, arguments,
# system messages, candidate drafts, provider errors or evaluator reference text.
_PRIVATE = re.compile(
    r"<\s*/?\s*(?:think|analysis)|\b(?:private|secret|password|authorization|bearer|"
    r"(?:api|access)[ _-]?key|(?:access|session|refresh)[ _-]?token)(?:\b|_)|\btoken\s*[:=]|"
    r"-----BEGIN|\b(?:sk-|gh[pousr]_)[a-zA-Z0-9_-]+|\b[0-9a-f]{32,}\b|"
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:/Users/|[a-z]:\\Users\\)",
    re.IGNORECASE,
)
TOOLS = frozenset({"add", "calculate", "search_notes", "read_note", "project_state"})


def safe_text(text: str) -> bool:
    return len(text.encode("utf-8")) <= 4096 and not _PRIVATE.search(text)


@contextmanager
def capture(callback: Sink) -> Iterator[None]:
    """Limit observers to one execution context and its child tasks."""
    failed = False

    def deliver(kind: str, fields: Row) -> None:
        nonlocal failed
        try:
            callback(kind, deepcopy(fields))
        except Exception:
            failed = True
            raise

    token = _sink.set(deliver)
    failure = _reported.set(False)
    try:
        yield
        # Provider and host boundaries deliberately convert exceptions to
        # public codes. A failed event sink must still fail the worker.
        if failed:
            raise RuntimeError("lab_trace_unavailable")
    finally:
        _reported.reset(failure)
        _sink.reset(token)


@contextmanager
def background() -> Iterator[None]:
    token = _lane.set("background")
    try:
        yield
    finally:
        _lane.reset(token)


def active() -> bool:
    return _sink.get() is not None


def run_failure(code: str) -> None:
    if not _reported.get():
        emit("error", error=code, failure_source=_failure(code))


def emit(kind: str, **fields: Any) -> None:
    if callback := _sink.get():
        if current := _turn.get():
            fields.update(current.coordinates, lane=_lane.get())
        callback(kind, fields)


def _failure(code: str | None) -> str | None:
    if not code:
        return None
    if code in {
        "missing_memory_source",
        "missing_prompt_evidence",
        "context_integrity",
        "context_revised",
        "note_unavailable",
    }:
        return "retrieval"
    if code in {
        "tool_execution",
        "tool_result_verification",
        "tool_failed",
        "tool_timeout",
        "verification_failed",
        "division_by_zero",
    }:
        return "tool"
    if code in {
        "unexpected_answer",
        "unexpected_call",
        "tool_selection",
        "invalid_tool_call",
        "invalid_arguments",
        "repeated_call",
        "tool_validation",
        "unverified_calculation",
        "missing_calculation",
        "ungrounded_inputs",
        "answer_verification",
        "unverified_tool_workflow",
        "workflow_verification",
        "missing_attribution",
        "final_answer_mismatch",
        "recall_mismatch",
        "abstention_mismatch",
    }:
        return "model"
    if code == "evaluator_failed":
        return "evaluator"
    return "runtime"


@dataclass
class Turn:
    coordinates: Row
    restricted: bool
    residency: str | None
    durations: dict[str, int] = field(default_factory=dict)
    attempts: int = 0
    rounds: list[Finish] = field(default_factory=list)
    repair: bool = False
    repairs: int = 0
    repair_rounds: list[Finish] = field(default_factory=list)
    tool_calls: int = 0
    completed: bool = False
    error: str | None = None
    timing: Row = field(default_factory=dict)

    def add(self, stage: str, elapsed: int) -> None:
        self.durations[stage] = self.durations.get(stage, 0) + elapsed

    def _usage(self) -> Row:
        # A partial response with no final usage must not lower a task's cost.
        complete = bool(self.rounds) and self.attempts == len(self.rounds)

        def total(rounds: list[Finish], *keys: str) -> int | None:
            values = [getattr(r, key) for r in rounds for key in keys]
            return sum(values) if complete and None not in values else None

        both = ("input_tokens", "output_tokens")
        tokens = total(self.rounds, *both)
        context_use = [
            r.input_tokens + r.output_tokens
            for r in self.rounds
            if r.input_tokens is not None and r.output_tokens is not None
        ]
        return {
            "input_tokens": total(self.rounds, "input_tokens"),
            "output_tokens": total(self.rounds, "output_tokens"),
            "total_tokens": tokens,
            "intermediate_tokens": total(self.rounds[:-1], *both),
            "repair_tokens": total(self.repair_rounds, *both),
            "peak_context_tokens": max(context_use) if tokens is not None else None,
            "load_ns": total(self.rounds, "load_ns"),
            "prompt_eval_ns": total(self.rounds, "prompt_eval_ns"),
            "eval_ns": total(self.rounds, "eval_ns"),
        }

    def complete(self, report: Row, scores: dict[str, bool], *, review: bool = False) -> None:
        status = report.get("status", "succeeded")
        category = report.get("diagnostics", {}).get("failure_category")
        error = self.error or report.get("error")
        criterion = {
            "unexpected_answer": "exact_response",
            "missing_memory_source": "source_confirmed",
            "unverified_tool_workflow": "verified_tool_workflow",
            "unexpected_call": "no_tool_calls",
        }.get(error or "")
        if criterion:
            scores = {criterion: False}
        correct = None
        if scores and (not review or scores.get("tool_selection") is False):
            correct = all(
                not ok if key in {"incorrect_claim", "unsupported_answer"} else ok
                for key, ok in scores.items()
            )
        source = _failure(error or category)
        if error or category:
            for step in report.get("diagnostics", {}).get("steps", []):
                if step["execution"] is False or step["result_verification"] is False:
                    source = _failure(step["error"]) or "tool"
                    break
        if correct is False and source is None:
            source = "model"
        if error:
            emit("error", error=error, failure_source=source)
        emit(
            "evaluation",
            scores=scores,
            correct=correct,
            review_required=review,
            failure_category=category,
            failure_source=source,
            error=error,
        )
        no_tools = self.coordinates["task"] in (
            "conversation",
            "follow_up",
            "constraint",
            "decision",
            "correction",
            "immediate",
            "rephrase",
            "instruction",
            "recall",
            "venue",
            "abstention",
            "unconfirmed",
            "memory",
            "instant",
            "warm",
        )
        emit(
            "task_completed",
            status=status,
            correct=correct,
            error=error,
            failure_source=source,
            residency=self.residency,
            first_token_ns=report.get("first_token_ns"),
            first_visible_ns=report.get("first_visible_ns"),
            elapsed_ns=report.get("elapsed_ns"),
            workflow_ns=self.durations.get("workflow", report.get("elapsed_ns")),
            background_first_token_ns=report.get("background_first_token_ns"),
            tool_calls=self.tool_calls,
            unnecessary_calls=self.tool_calls if no_tools else 0,
            tool_ns=self.durations.get("tool", 0),
            retrieval_ns=self.durations.get("retrieval"),
            verification_ns=self.durations.get("verification"),
            **self._usage(),
        )
        self.completed = True


_turn = ContextVar[Turn | None]("lab_turn", default=None)


def current_turn() -> Turn | None:
    return _turn.get()


@contextmanager
def task(
    name: str,
    prompt: str,
    arm: str = "prime",
    repeat: int = 1,
    *,
    restricted: bool = False,
    scored: bool = True,
    residency: str | None = None,
) -> Iterator[None]:
    if not active():
        yield
        return
    current = Turn(
        {"task": name, "arm": arm, "repeat": repeat, "scored": scored},
        restricted,
        residency,
    )
    token = _turn.set(current)
    try:
        emit("task_started", restricted=restricted, **({} if restricted else {"prompt": prompt}))
        if arm == "bare":
            emit("profile_selected", profile="bare", policy=None, repairs=0)
        yield
    except (Exception, asyncio.CancelledError, GeneratorExit) as exc:
        if not current.completed:
            _reported.set(current.error is not None or not isinstance(exc, GeneratorExit))
            current.error = current.error or (
                exc.code
                if isinstance(exc, ModelError)
                else "cancelled"
                if isinstance(exc, asyncio.CancelledError)
                else "incomplete_check"
                if isinstance(exc, GeneratorExit)
                else "runtime_failure"
            )
            current.complete({**current.timing, "status": "failed"}, {})
        raise
    finally:
        _turn.reset(token)


def stage(sample: StageSample) -> None:
    if current := _turn.get():
        if sample.stage == "profile":
            current.repair = sample.repairs > current.repairs
            current.repairs = sample.repairs
            emit(
                "profile_selected",
                profile=sample.mode or "legacy",
                policy=sample.policy,
                repairs=sample.repairs,
                planning_stages=sample.planning_stages,
                evicted_blocks=sample.evicted_blocks,
            )
        elif sample.elapsed_ns is not None:
            current.add(sample.stage, sample.elapsed_ns)


def submitted(prompt: Inference, budget: Budget, bound: int, model_round: int) -> None:
    current = _turn.get()
    if not current:
        return
    current.attempts += 1
    background = [m.content for m in prompt.messages if m.background]
    fields: Row = {}
    if not current.restricted:
        # Only records from the disposable fixture are eligible. Tool outputs
        # have their own projection following the independent result check.
        fields["context"] = [
            f"{m.role}: {m.content}"
            for m in prompt.messages
            if m.role in ("user", "assistant")
            and not m.calls
            and m.content != prompt.text
            and safe_text(m.content)
        ]
        fields["prompt"] = prompt.text
    emit(
        "prompt_submitted",
        model_round=model_round,
        restricted=current.restricted,
        tools=[tool for tool in prompt.tools if tool in TOOLS],
        input_bound_bytes=bound,
        context_budget=budget.context_tokens,
        background_bytes=sum(len(text.encode()) for text in background),
        tool_result_bytes=sum(len(m.content.encode()) for m in prompt.messages if m.role == "tool"),
        truncation_allowed=False,
        **fields,
    )
    emit("generation_started", model_round=model_round, repair=current.repair)


def generated(part: Finish | ToolCall, model_round: int, elapsed: int) -> None:
    if current := _turn.get():
        if isinstance(part, ToolCall):
            emit(
                "tool_proposed",
                model_round=model_round,
                name=part.name if part.name in TOOLS else "unregistered",
            )
            return
        current.rounds.append(part)
        if current.repair:
            current.repair_rounds.append(part)
        emit(
            "generation_completed",
            model_round=model_round,
            elapsed_ns=elapsed,
            input_tokens=part.input_tokens,
            output_tokens=part.output_tokens,
            eval_ns=part.eval_ns,
            load_ns=part.load_ns,
            prompt_eval_ns=part.prompt_eval_ns,
            total_ns=part.duration_ns,
        )


def response(reply: BrainResponse | None, timing: Row) -> None:
    if current := _turn.get():
        current.timing = timing
        if reply and reply.status == Status.SUCCEEDED:
            hidden = current.restricted or not safe_text(reply.text)
            emit("response", restricted=hidden, **({} if hidden else {"response": reply.text}))


@contextmanager
def grading() -> Iterator[None]:
    try:
        yield
    except Exception:
        if current := _turn.get():
            current.error = "evaluator_failed"
        raise


def qualified(row: Row) -> None:
    """Apply the remote release policy before aggregation or persistence."""
    if current := _turn.get():
        review = "review_text" in row
        if current.restricted or (review and not safe_text(row["review_text"])):
            row.pop("review_text", None)
        if current.restricted:
            for step in row["diagnostics"]["steps"]:
                step.pop("verified_result", None)
        scores: dict[str, bool] = {
            key: row[key]
            for key in (
                "answer_correct",
                "instruction_following",
                "recall",
                "tool_selection",
                "multistep",
                "unsupported_answer",
                "incorrect_claim",
                "source_grounded",
                "abstention",
            )
            if key in row
        }
        current.complete(row, scores, review=review)


def probe(report: Row) -> None:
    if current := _turn.get():
        if "foreground" in report:
            current.complete(
                {
                    **report["foreground"],
                    "background_first_token_ns": report["background_first_token_ns"],
                },
                {"cancellation": report["cancelled"]},
            )
        else:
            scores = {"exact_response": True, "provider_and_profile": True, "visible_output": True}
            if current.coordinates["task"] == "tools":
                scores["verified_tool_workflow"] = True
            else:
                scores["no_tool_calls"] = True
            if current.coordinates["task"] == "memory":
                scores["source_confirmed"] = True
            current.complete(report, scores)


def resources(reading: Row, when: str) -> None:
    if current := _turn.get():
        provider = reading["provider"] if "provider" in reading else reading["after"]
        if when == "before":
            current.residency = provider["residency"]
        emit(
            "resources",
            when=when,
            gpu=reading["gpu"],
            provider=provider,
            system=reading.get("system"),
        )
