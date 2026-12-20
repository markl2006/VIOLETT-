"""Per-attempt consumption and termination evidence for bounded local inference."""

import asyncio
from contextlib import aclosing
from dataclasses import replace
from time import perf_counter_ns

from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError, input_size
from violett.prime.types import Budget, Finish, ToolCall

from ..local_models import Meter

TIMINGS = ("duration_ns", "eval_ns", "prompt_eval_ns", "load_ns")
USAGE = ("input_tokens", "output_tokens")
WIRE = dict(
    zip(
        USAGE + TIMINGS,
        (
            "prompt_eval_count",
            "eval_count",
            "total_duration",
            "eval_duration",
            "prompt_eval_duration",
            "load_duration",
        ),
        strict=True,
    )
)
LIMITS = {"output_limit", "generation_limit", "context_limit", "step_limit", "deadline_exceeded"}
ERRORS = LIMITS | {
    "invalid_tool_call",
    "provider_protocol",
    "provider_failed",
    "incomplete_response",
    "provider_timeout",
    "provider_disconnected",
    "cancelled",
    "missing_usage",
    "inference_failure",
}


def count(n):
    return type(n) is int and 0 <= n < 2**53


def consumption(calls: list[dict]) -> int | None:
    if not calls or any(not count(c[k]) for c in calls for k in USAGE):
        return None
    return sum(c[k] for c in calls for k in USAGE)


class Ledger(Meter):
    """Fail closed on unmeasured consumption. Never conflate bytes with emitted tokens."""

    def __init__(self, provider, *, compact=False, matched=False, single=False):
        if getattr(provider, "cloud", False) or getattr(provider, "reserve_micros", 0):
            raise ModelError("invalid_configuration")
        super().__init__(provider)
        self.max_calls = 1 if single else (4 if compact else 6)
        self.max_output = 1024 if compact else 2048
        self.matched = matched
        self.calls: list[dict] = []
        self.features: dict[str, int] = {}

    def allowance(self, size: int = 0) -> int:
        if len(self.calls) >= self.max_calls or size > 8192 - self.max_output:
            return 0
        if self.calls and (consumption(self.calls) is None or self.calls[-1]["error"]):
            return 0
        left = self.max_output - sum(c["output_tokens"] for c in self.calls)
        if self.matched:
            left = min(left, 8192 - size - (consumption(self.calls) or 0))
        return max(0, left)

    def budget(self) -> Budget:
        if not self.allowance():
            raise ModelError("generation_limit")
        return Budget(
            context_tokens=8192 - self.max_output, output_tokens=self.allowance(), seconds=120
        )

    async def stream(self, prompt, budget):
        if prompt.tools or prompt.definitions or prompt.requested:
            raise ModelError("invalid_tool_call")
        size = input_size(prompt)
        cap = min(self.allowance(size), budget.output_tokens)
        if cap <= 0:
            raise ModelError(
                "context_limit" if size > budget.context_tokens else "generation_limit"
            )
        attempt = dict.fromkeys(WIRE)
        attempt.update(
            input_bound=size,
            output_cap=cap,
            output_bytes=0,
            completed=False,
            error=None,
            elapsed_ns=0,
        )
        self.calls.append(attempt)
        self.inputs.append(size)
        start = perf_counter_ns()
        provider = self.provider

        def observe(counters):
            for key, wire in WIRE.items():
                if count(counters.get(wire)):
                    attempt[key] = counters[wire]

        if isinstance(provider, OllamaProvider):
            provider = replace(provider, observe_usage=observe)
        finish = None
        native = False
        try:
            async with aclosing(
                provider.stream(prompt, replace(budget, output_tokens=cap))
            ) as stream:
                async for part in stream:
                    if finish is not None:
                        raise ModelError("provider_protocol")
                    if isinstance(part, ToolCall):
                        native = True
                    elif isinstance(part, Finish):
                        finish = part
                        for key in WIRE:
                            value = getattr(part, key)
                            if value is not None:
                                if not count(value):
                                    raise ModelError("provider_protocol")
                                attempt[key] = value
                    elif isinstance(part, str):
                        attempt["output_bytes"] += len(part.encode("utf-8"))
                        if attempt["output_bytes"] > cap:
                            raise ModelError("output_limit")
                        yield part
                    else:
                        raise ModelError("provider_protocol")
            if finish is None or finish.reason != "stop":
                raise ModelError(
                    "output_limit"
                    if finish and finish.reason == "length"
                    else "incomplete_response"
                )
            if consumption([attempt]) is None:
                raise ModelError("missing_usage")
            if attempt["output_tokens"] > cap:
                raise ModelError("output_limit")
            if attempt["input_tokens"] > budget.context_tokens:
                raise ModelError("context_limit")
            if self.matched and consumption(self.calls) > 8192:
                raise ModelError("generation_limit")
            if native:
                raise ModelError("invalid_tool_call")
            self.rounds.append(finish)
            attempt["completed"] = True
            yield finish
        except ModelError as exc:
            attempt["error"] = exc.code if exc.code in ERRORS else "inference_failure"
            raise
        except (asyncio.CancelledError, GeneratorExit):
            if not attempt["completed"]:
                attempt["error"] = "cancelled"
            raise
        finally:
            attempt["elapsed_ns"] = perf_counter_ns() - start
            if not attempt["completed"] and not attempt["error"]:
                attempt["error"] = "inference_failure"
