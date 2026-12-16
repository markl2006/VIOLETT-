"""One bounded model generation. No action can be dispatched from a stream callback."""

import re
from contextlib import aclosing
from dataclasses import dataclass, field, replace

from .actions import ActionError, args_hash
from .dialogue import Step
from .routing import Inference, ModelError, ModelRouter, input_size, output_size
from .types import Finish, ToolCall
from .work import Job
from .workflow import Record


@dataclass
class Generation:
    parts: list[str] = field(default_factory=list)
    calls: list[ToolCall] = field(default_factory=list)


async def generate(
    job: Job,
    prompt: Inference,
    router: ModelRouter,
    record: Record,
) -> Generation:
    metrics = job.metrics
    if metrics.model_rounds >= job.budget.max_rounds + 1 + job.budget.max_retries:
        raise ModelError("generation_limit")
    remaining = job.budget.output_tokens - metrics.output_tokens
    if remaining <= 0:
        raise ModelError("output_limit")
    if job.elapsed >= job.budget.seconds:
        raise ModelError("deadline_exceeded")
    spent = job.reserved_micros
    limits = replace(
        job.budget,
        output_tokens=remaining,
        seconds=job.budget.seconds - job.elapsed,
        max_cost_micros=job.budget.max_cost_micros - spent,
    )
    metrics.model_rounds += 1
    job.in_flight = "model"
    # If the process dies before receiving usage, don't automatically spend this budget twice.
    job.reserved_micros = job.budget.max_cost_micros
    input_bound = input_size(prompt)
    record("inference", input_bound=input_bound, round=metrics.model_rounds)
    generation = Generation()
    used = 0
    finish = Finish("stop")
    try:
        async with aclosing(router.stream(job.uid, prompt, limits)) as stream:
            async for chunk in stream:
                job.provider = chunk.provider
                job.reserved_micros = spent + chunk.cost_micros
                value = chunk.content
                if isinstance(value, Finish):
                    finish = value
                    continue
                used += output_size(value)
                if isinstance(value, ToolCall):
                    if not chunk.supports_tools and not prompt.requested:
                        raise ActionError("unexpected_call")
                    # A provider can reuse or mutate its arguments after yielding a chunk.
                    generation.calls.append(ToolCall(value.name, dict(value.arguments)))
                    if len(generation.calls) > limits.max_steps:
                        raise ActionError("step_limit")
                else:
                    generation.parts.append(value)
    except ModelError as exc:
        job.reserved_micros = spent + exc.cost_micros
        metrics.finish_reason = exc.code
        raise
    finally:
        metrics.input_tokens += input_bound if finish.input_tokens is None else finish.input_tokens
        metrics.output_tokens += used if finish.output_tokens is None else finish.output_tokens
    metrics.finish_reason = finish.reason
    metrics.provider_ns += finish.duration_ns or 0
    if finish.input_tokens is not None and finish.output_tokens is not None:
        metrics.reported_rounds += 1
    job.in_flight = ""
    return generation


def accept_calls(job: Job, prompt: Inference, calls: list[ToolCall]) -> None:
    """Freeze a complete batch. No side effects until every proposal has been checked."""
    if prompt.requested:
        if len(calls) != 1 or args_hash(calls[0]) != args_hash(prompt.requested):
            raise ActionError("unexpected_call")
        job.proposed = True
        return
    failures = sum(bool(step.error) for step in job.dialogue.steps)
    if job.cognition and failures + job.cognition.repairs > job.budget.max_retries:
        raise ActionError("retry_limit")
    if job.metrics.tool_rounds >= job.budget.max_rounds:
        raise ActionError("round_limit")
    if len(job.dialogue.steps) + len(calls) > job.budget.max_steps:
        raise ActionError("step_limit")
    seen = {args_hash(step.call) for step in job.dialogue.steps}
    for call in calls:
        if not isinstance(call.name, str) or call.name not in prompt.tools:
            job.metrics.invalid_calls += 1
            raise ActionError("not_allowed")
        if type(call.arguments) is not dict or any(
            type(k) is not str or type(v) not in (str, int, bool) for k, v in call.arguments.items()
        ):
            job.metrics.invalid_calls += 1
            raise ActionError("invalid_arguments")
        digest = args_hash(call)
        if digest in seen:
            raise ActionError("repeated_call")
        seen.add(digest)
    job.metrics.tool_rounds += 1
    job.dialogue.steps.extend(Step(call, job.metrics.tool_rounds) for call in calls)


def answer_text(generation: Generation) -> str:
    answer = "".join(generation.parts)
    if not answer.strip():
        raise ModelError("incomplete_response")
    if re.search(r"<\s*/?\s*(?:think|thinking|analysis)\b", answer, re.IGNORECASE):
        raise ModelError("hidden_content")
    return answer
